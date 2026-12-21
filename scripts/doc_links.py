"""项目 Markdown 的本地链接与标题检查。只识别仓库使用的 Markdown 语法。"""

import html
import re
from pathlib import Path
from typing import Iterator, List, Set, Tuple
from urllib.parse import unquote


_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_CODE = re.compile(r"(?<!`)(`+)(?!`)(.*?)\1(?!`)")
_LINK = re.compile(
    r"""(?<!\\)\[[^\]]*\]\(\s*(<[^<>]+>|(?:\([^()]*\)|[^()\s])+)"""
    r"""(?:\s+(?:"[^"]*"|'[^']*'|\([^)]*\)))?\s*\)"""
)
_DEFINITION = re.compile(r"^ {0,3}\[[^\]]+\]:\s*(<[^<>]+>|\S+)")


def prose_lines(content: str) -> Iterator[Tuple[int, str]]:
    fence = ""
    comment = False
    for number, line in enumerate(content.splitlines(), 1):
        unquoted = re.sub(r"^(?: {0,3}> ?)+", "", line)
        marker = _FENCE.match(unquoted)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
            continue
        if not comment and marker and (marker[1][0] == "~" or "`" not in marker[2]):
            fence = marker[1]
            continue
        if comment:
            _, end, line = line.partition("-->")
            comment = not end
        line = re.sub(r"<!--.*?-->", "", line)
        if "<!--" in _CODE.sub("", line):
            line = line.partition("<!--")[0]
            comment = True
        # 规格中的嵌套列表会缩进四格以上，仍可能引用实现或回归用例。
        if not line.startswith(("    ", "\t")) or re.match(r"^\s+(?:[-+*]|\d+[.)])\s+", line):
            yield number, line


def _anchors(content: str) -> Set[str]:
    anchors = set()
    for _, line in prose_lines(content):
        heading = re.match(r"^ {0,3}#{1,6}\s+(.+)", line)
        if not heading:
            continue
        title = re.sub(r"\s+#+\s*$", "", heading[1]).strip()
        title = re.sub(r"\[([^]]+)\]\([^)]*\)", r"\1", title)
        title = _CODE.sub(lambda m: html.escape(m[2]), title)
        title = html.unescape(re.sub(r"<[^>]+>", "", title))
        base = re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-")
        slug, suffix = base, 0
        while slug in anchors:
            suffix += 1
            slug = f"{base}-{suffix}"
        anchors.add(slug)
    return anchors


def _destinations(line: str) -> Iterator[str]:
    line = _CODE.sub("code", line)
    for match in _LINK.finditer(line):
        yield match[1]
    definition = _DEFINITION.match(line)
    if definition:
        yield definition[1]


def link_errors(root: Path, missing=None) -> List[str]:
    root = root.resolve()
    sources = [root / "README.md"]
    sources.extend(root / name for name in ("AGENTS.md", "PROJECT_INDEX.md", "design.md")
                   if (root / name).is_file())
    for folder in ("docs/context", "specs"):
        sources.extend(sorted((root / folder).rglob("*.md")))
    anchors = {}
    errors = []
    if missing is None:
        missing = {}
    for source in sources:
        source.resolve().relative_to(root)
        for number, line in prose_lines(source.read_text("utf-8-sig")):
            for dest in _destinations(line):
                if dest.startswith("<") and dest.endswith(">"):
                    dest = dest[1:-1]
                if re.match(r"^[a-zA-Z][\w+.\-]*:|^[/\\]", dest) or re.search(r"<[^<>]+>", dest):
                    continue
                path, _, fragment = dest.partition("#")
                path, fragment = unquote(path.partition("?")[0]), unquote(fragment)
                if Path(path).anchor:
                    continue
                where = f"{source.relative_to(root).as_posix()}:{number}"
                try:
                    target = (source.parent / path).resolve() if path else source
                    target.relative_to(root)
                except (ValueError, OSError, RuntimeError):
                    errors.append(f"{where} 无法定位项目内目标 {dest}")
                    continue
                if not target.exists():
                    missing.setdefault(path, []).append(where)
                elif fragment and target.suffix.lower() == ".md" and target.is_file():
                    if target not in anchors:
                        anchors[target] = _anchors(target.read_text("utf-8-sig"))
                    if fragment not in anchors[target]:
                        errors.append(f"{where} {dest} 缺少标题锚点 #{fragment}")
    if missing:
        locations = "、".join(f"{key} ({', '.join(missing[key])})" for key in sorted(missing))
        errors.insert(0, f"请修正或移除失效路径 {locations}")
    return errors
