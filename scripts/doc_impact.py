"""只读 Git 影响分析。文件和工具行的差异仅为复核线索。"""
from collections import defaultdict
from pathlib import Path
import re
import subprocess
from typing import List, Optional

if __package__:
    from .doc_links import prose_lines
else:
    from doc_links import prose_lines


README = "README.md"
CHECKLIST = "specs/release_checklist.md"
MAP = "docs/context/MAP.md"
RUNBOOK = "docs/context/RUNBOOK.md"
SORTER = "specs/export_sorter.md"


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "--no-optional-locks", *args], cwd=root,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True,
    )
    return result.stdout.decode("utf-8-sig", errors="replace")


def _changes(root, base):
    changes = defaultdict(list)

    def diff(label, *args):
        data = _git(root, "diff", "--no-ext-diff", "--no-textconv", "--name-status",
                    "-z", "--find-renames", *args, "--")
        fields = iter(data.rstrip("\0").split("\0") if data else ())
        for code in fields:
            path = next(fields)
            if code.startswith("R"):
                target = next(fields)
                changes[path].append(f"{label}移至 {target}")
                changes[target].append(f"{label}来自 {path}")
            else:
                action = {"D": "删除", "A": "新增", "M": "修改"}.get(code, code)
                changes[path].append(label + action)

    if base is None:
        diff("已暂存", "--cached")
        diff("未暂存")
        for path in _git(root, "ls-files", "--others", "--exclude-standard", "-z").split("\0"):
            if path:
                changes[path].append("未跟踪")
    else:
        diff("已提交", base, "HEAD")
    return changes


def _document(root: Path, path: str, revision: Optional[str]) -> Optional[str]:
    if revision:
        try:
            return _git(root, "cat-file", "blob", f"{revision}:{path}")
        except subprocess.CalledProcessError:
            return None  # 新增、删除或移动的一侧可能没有该路径。
    file = root / path
    if file.is_symlink() or root.resolve() not in file.resolve().parents or not file.is_file():
        return None
    return file.read_text(encoding="utf-8-sig", errors="replace")


def _content(text):
    text = re.sub(r"(?<!\d)\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}日?"
                  r"(?:[ T]+\d\d?:\d\d(?::\d\d)?(?:\.\d+)?Z?)?"
                  r"|(?<!\d)\d\d?:\d\d:\d\d(?!\d)", "", text)
    return "".join(text.split())


def _status(before, after):
    if after is None:
        return "缺失或已移走"
    if before == after:
        return "未改"
    if _content(before or "") == _content(after):
        return "仅日期时间或空白"
    return "有内容变化" if before is not None else "新增"


def _rows(readme, tools):
    # 旧提交的工具表允许不同表头；只从正文提取当前仍注册的 ID。
    rows = {}
    for _, line in prose_lines(readme or ""):
        if line.lstrip().startswith("|"):
            for key in re.findall(r"\|\s*`?(\w+)`?\s*(?=\|)", line):
                if key in tools:
                    rows[key] = line
    return rows


def _affected(path, tools, rows):
    """按服务、窗口及同名测试定位工具。共用底层能力按可能受影响的范围列举。"""
    stem = re.sub(r"^(?:test_|app_)", "", Path(path).stem).lstrip("_")
    if path.startswith("src/xytd_cam/modules/") and Path(path).parent.name in ("origin", "line_check", "drill", "copper"):
        stem = f"{Path(path).parent.name}_{stem}"
    ids = {key for key in tools if stem == key or stem.startswith(key + "_")}
    docs = set()
    if path.startswith("src/xytd_cam/ui/"):
        docs.add("design.md")
    if stem.startswith(("step_naming", "genesis_client", "rpc_", "gateway_client", "runner")):
        ids.update(tools)
        docs.add(MAP)
    elif stem.startswith(("export_sorter", "export_widgets")):
        ids.update(key for key in tools if key.startswith("output_") or key == "makedwg")
        docs.add(SORTER)
    elif stem.startswith(("drl_", "check_drl", "delete_dup_hole")):
        ids.add("output_drl")
    elif stem.startswith("fengbian"):
        ids.update(key for key in tools if key.startswith("fengbian_"))
    elif stem.startswith("line_"):
        ids.update(("line_check", "analyze_width_spacing"))
    elif stem.startswith("origin_"):
        # 原稿各入口在 README 中直接链接实现。公用窗口及复核代码跨两组服务。
        source = stem if stem in ("origin_geometry", "origin_operations") else "origin_"
        ids.update(key for key, row in rows.items() if f"/modules/{source.replace('_', '/')}" in row or f"/modules/{source}" in row)
    elif stem.startswith(("installer", "recorder", "build_installer", "bind_dev_hotkey")):
        docs.update((RUNBOOK, MAP, CHECKLIST))
    elif stem.startswith(("check_release", "sync_docs", "doc_impact", "doc_links")):
        docs.update(("AGENTS.md", RUNBOOK, "PROJECT_INDEX.md"))
    elif stem.startswith(("tokens", "dock", "liquid_theme", "base_dialog", "ui_smoke")):
        docs.update(("design.md", MAP, CHECKLIST))
    ids.intersection_update(tools)
    if not ids and not docs:
        docs.add("PROJECT_INDEX.md")
    return ids, docs


def _review_hint(key, row):
    if key in ("slot_add_one", "delete_dup_hole", "endhole", "output_drl"):
        return "源 Step、选层、写前检查、失败后恢复与异常件处置"
    if key.startswith("output_") or key == "makedwg":
        return "导出前提、临时层、分拣及失败交付边界"
    if key in ("line_check", "analyze_width_spacing"):
        return "测量口径、阈值、定位与样本范围"
    if "/modules/origin/" in row or "/modules/origin_" in row:
        return "原稿选区、操作顺序与复核条件"
    return "入口、前置条件、异常处理与验证范围"


def _report(root, tools, base):
    changes = _changes(root, base)
    old, new = base or "HEAD", "HEAD" if base else None
    readme = _document(root, README, new)
    previous = _document(root, README, old) if README in changes else readme
    rows, old_rows = _rows(readme, tools), _rows(previous, tools)
    statuses = {}
    sources = defaultdict(list)
    docs = defaultdict(set)
    shared = []
    for path, actions in sorted(changes.items()):
        label = "、".join(actions)
        if path in (README, "AGENTS.md", "PROJECT_INDEX.md", "design.md") or (
                path.startswith(("specs/", "docs/context/")) and path.endswith(".md")):
            if path == README:
                state = _status(previous, readme)
            else:
                state = _status(_document(root, path, old), _document(root, path, new))
            statuses[path] = label if label.endswith(state) else f"{label}，{state}"
        elif path.startswith(("src/", "tests/", "scripts/")) or path == "requirements.txt":
            ids, extra = _affected(path, tools, rows)
            source = f"{path}（{label}）"
            if ids and len(ids) == len(tools):
                shared.append(source)
                source = "见共用变动"
            for key in ids or {"其他或共享入口"}:
                if source not in sources[key]:
                    sources[key].append(source)
                docs[key].update(extra)

    lines = []
    if statuses:
        lines.append("文档变动")
        lines.extend(f"  {p}（{s}）" for p, s in statuses.items())
    if shared:
        lines.append("共用变动（请核对所有工具）")
        lines.extend("  " + change for change in shared)
    for key in sorted(sources):
        title = key
        targets = {README} | docs[key]
        if key in tools:
            title += " " + tools[key][0]
            targets.add(CHECKLIST)
            targets.update(re.findall(r"\]\((specs/[\w./-]+\.md)(?:#[^)]*)?\)", rows.get(key, "")))
        review = []
        for path in sorted(targets):
            state = statuses.get(path, "未改")
            if path == README and key in tools:
                state = "工具行" + _status(old_rows.get(key), rows.get(key))
            review.append(f"{path}（{state}）")
        lines.append(f"[待核实] {title}　" + "、".join(sources[key]))
        lines.append(f"  核对{_review_hint(key, rows.get(key, ''))}　" + "、".join(review))
    if sources:
        lines.append("文档变动仍需人工复核。仅重构、注释或测试可说明无需更新的理由。")
    return lines or ["未发现相关变动。"]


def impact_report(root: Path, tools: dict, base: Optional[str] = None) -> List[str]:
    """默认查看暂存区及工作树。指定基线时仅比较该提交到 HEAD。"""
    try:
        if _git(root, "rev-parse", "--show-prefix").strip():
            return ["Git 影响分析不可用，当前目录不是仓库根目录。"]
        if base is not None:
            try:
                base = _git(root, "rev-parse", "--verify", "--end-of-options",
                            base + "^{commit}").strip()
            except subprocess.CalledProcessError as exc:
                raise ValueError(f"无效的 Git 基线 {base!r}，请指定本地提交。") from exc
        return _report(root, tools, base)
    except (OSError, subprocess.CalledProcessError) as exc:
        return [f"Git 影响分析不可用，请人工核对变动范围（{exc}）。"]
