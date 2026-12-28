"""Genesis INFO 文件和 Gateway 当前页快照共用的判码与整文件读取。"""

from __future__ import annotations

import codecs
import locale
import re
from pathlib import Path
from typing import Iterable


ENCODING = getattr(locale, "getencoding", lambda: locale.getpreferredencoding(False))() or "mbcs"


def _info_encoding(chunks: Iterable[bytes], native: str, *, pipe_features: bool = False) -> str:
    """E105 管道的 FEATURES 采用本机代码页。其他来源及带 BOM 的文本优先 UTF-8。"""
    # 严格验证至末尾，不让增量 utf-8-sig 解码器吞掉截断的 BOM。
    decoder = codecs.getincrementaldecoder("utf-8")()
    local = None
    first = True
    try:
        for chunk in chunks:
            if first:
                first = False
                # CD BC 在 GBK 和 UTF-8 都能解码。不能用文字内容推断来源。
                if (pipe_features and re.fullmatch(rb"### Layer - \S+ features data ###\r?",
                                                   chunk.partition(b"\n")[0])
                        and codecs.lookup(native).name == "gbk"):
                    local = codecs.getincrementaldecoder(native)()
            decoder.decode(chunk)
            if local is not None:
                try:
                    local.decode(chunk)
                except UnicodeDecodeError:
                    local = None
        decoder.decode(b"", final=True)
    except UnicodeDecodeError:
        return native
    if local is not None:
        try:
            local.decode(b"", final=True)
        except UnicodeDecodeError:
            return "utf-8-sig"
        return native
    return "utf-8-sig"


def read_genesis_text(path: Path, native: str, *, pipe_features: bool = False) -> str:
    data = path.read_bytes()
    if data.isascii():
        return data.decode("ascii")
    return data.decode(_info_encoding((data,), native, pipe_features=pipe_features))
