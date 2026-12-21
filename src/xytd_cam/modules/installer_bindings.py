"""Installer bindings."""

from __future__ import annotations

import re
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
