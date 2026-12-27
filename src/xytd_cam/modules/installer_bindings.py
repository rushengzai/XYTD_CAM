"""Installer bindings."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional, Tuple


CSH_FILENAME = "xytd_dock.csh"


_BINDING = re.compile(r"^[ \t]*BINDING[ \t\r\n]*\{(?P<body>[^}]*)\}", re.IGNORECASE | re.MULTILINE)
_FIELD = re.compile(r"[#;][^\r\n]*|(?<!\S)(?P<key>KEY|SCRIPT)[ \t]*=[ \t]*(?P<value>[^\s#;{}]*)",
                    re.IGNORECASE)
_BOM = b"\xef\xbb\xbf"


def _matching_bindings(text: str, hotkey: str):
    for block in _BINDING.finditer(text):
        fields = {}
        for field in _FIELD.finditer(block["body"]):
            if field["key"]:
                fields.setdefault(field["key"].upper(), field)
        key = fields.get("KEY")
        if key is not None and key["value"].casefold() == hotkey.casefold():
            yield block, fields.get("SCRIPT")


def find_bound_script(text: str, hotkey: str = "F10") -> str:
    match = next(_matching_bindings(text, hotkey), None)
    return match[1]["value"] if match is not None and match[1] is not None else ""


def patch_bindings_text(text: str, hotkey: str = "F10", script: str = CSH_FILENAME) -> str:
    newline = "\r\n" if "\r\n" in text else "\n"
    matches = list(_matching_bindings(text, hotkey))
    if not matches:
        separator = newline if text and not text.endswith(("\r", "\n")) else ""
        return text + separator + newline.join((
            "   BINDING {", f"       KEY={hotkey}", f"       SCRIPT={script}", "   }", "",
        ))
    for block, field in reversed(matches):
        if field is not None:
            start, end = field.span("value")
            start, end = start + block.start("body"), end + block.start("body")
            text = text[:start] + script + text[end:]
        else:
            closing = block.end() - 1
            line = text.rfind("\n", block.start(), closing) + 1
            if line > block.start() and not text[line:closing].strip():
                text = text[:line] + f"       SCRIPT={script}" + newline + text[line:]
            else:
                text = text[:closing] + newline + f"       SCRIPT={script}" + newline + text[closing:]
    return text


def remove_binding_text(text: str, hotkey: str = "F10", script: str = CSH_FILENAME) -> str:
    for block, field in reversed(list(_matching_bindings(text, hotkey))):
        if field is not None and field["value"].casefold() == script.casefold():
            end = block.end()
            line_break = re.match(r"[ \t]*\r?\n", text[end:])
            if line_break:
                end += line_break.end()
            text = text[:block.start()] + text[end:]
    return text


def _decode_bindings(data: bytes) -> Tuple[bytes, str]:
    bom = _BOM if data.startswith(_BOM) else b""
    raw = data[len(bom):]
    if b"\0" in raw:
        raise ValueError("bindings 文件编码不受支持。")
    return bom, raw.decode("latin-1")


def _read_optional(path: Path) -> Optional[bytes]:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _check_snapshot(path: Path, expected: Optional[bytes], *, moved: Optional[Path] = None) -> None:
    if _read_optional(moved or path) != expected:
        raise ValueError(f"{path.name} 在操作期间已更改，请核对最新内容后重试。")


def _check_upgrade_binding(current: bytes, backup: Optional[bytes], hotkey: str) -> None:
    """旧版允许重新接管已还原的原绑定，不接管没有对应备份的外部改动。"""
    _, text = _decode_bindings(current)
    matches = list(_matching_bindings(text, hotkey))
    if matches and all(field and field["value"].casefold() == CSH_FILENAME.casefold() for _, field in matches):
        return
    _, original = _decode_bindings(backup or b"")
    if [block[0] for block, _ in matches] != [block[0] for block, _ in _matching_bindings(original, hotkey)]:
        raise ValueError(f"{hotkey} 绑定已被修改，升级已停止。请另存当前 bindings，"
                         f"核对并恢复套件或原备份中的 {hotkey} 绑定后重试。")


def _restore_bindings(current: bytes, backup: Optional[bytes], hotkey: str) -> bytes:
    bom, text = _decode_bindings(current)
    if backup is None:
        return bom + remove_binding_text(text, hotkey).encode("latin-1")
    old_bom, original = _decode_bindings(backup)
    if current == old_bom + patch_bindings_text(original, hotkey).encode("latin-1"):
        return backup
    original_blocks = [block[0] for block, _ in _matching_bindings(original, hotkey)]
    managed = [block for block, field in _matching_bindings(text, hotkey)
               if field is not None and field["value"].casefold() == CSH_FILENAME.casefold()]
    if not original_blocks:
        return bom + remove_binding_text(text, hotkey).encode("latin-1")
    for index in reversed(range(len(managed))):
        block = managed[index]
        restored = original_blocks[index] if index < len(original_blocks) else ""
        text = text[:block.start()] + restored + text[block.end():]
    return bom + text.encode("latin-1")


def _undo_f10(original: bytes, published: bytes, current: bytes) -> Optional[bytes]:
    """只有单一 F10 块仍与发布时完全一致，且能逐字节往返时，才合并外部改动。"""
    def publish(data):
        bom, text = _decode_bindings(data)
        return bom + patch_bindings_text(text).encode("latin-1")

    def blocks(data):
        return [block[0] for block, _ in _matching_bindings(_decode_bindings(data)[1], "F10")]

    if publish(original) != published or len(blocks(published)) != 1 or blocks(current) != blocks(published):
        return None
    merged = _restore_bindings(current, original, "F10")
    return merged if publish(merged) == current else None


def _rollback_file(target: Path, previous: Path, published: bytes) -> None:
    """先移走本次发布件。无法合并时由事务保留 .old-live-*，原件仍走既有回退。"""
    live = previous.with_name(".old-live-" + target.name)
    target.replace(live)
    current = live.read_bytes()
    if current != published:
        merged = None
        if target.name == "bindings" and previous.exists():
            original = previous.read_bytes()
            try:
                merged = _undo_f10(original, published, current)
            except ValueError:
                pass
        if merged is None:
            raise RuntimeError(f"{target.name} 在发布后又被修改，无法安全合并。最新内容保留在 {live}，请核对后恢复。")
        # 在保留原权限的文件上更新内容，写入异常时两份输入均留在暂存区。
        saved = previous.with_name(".old-before-bindings")
        saved.write_bytes(original)
        previous.write_bytes(merged)
        saved.unlink()
    live.unlink()


def _restore_previous(previous: Path, target: Path) -> None:
    # ExitStack 在上一项撤回失败后仍会继续。此时目标可能仍包含用户的最新改动。
    if target.exists():
        raise RuntimeError(f"未覆盖现有文件 {target}，请核对暂存原件 {previous}。")
    previous.replace(target)
