"""在 Genesis 管道中执行单个无头 RPC 事务。"""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING, Optional, Sequence

if TYPE_CHECKING:
    from pathlib import Path

if not __package__ and not getattr(sys, "frozen", False):
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def __getattr__(name):
    if name == "TOOL_SPECS":
        from xytd_cam.ui.contracts import TOOL_SPECS
        return TOOL_SPECS
    if name == "GenesisClient":
        from xytd_cam.core.genesis_client import GenesisClient
        return GenesisClient
    if name == "setup_logging":
        from xytd_cam.core.logging_utils import setup_logging
        return setup_logging
    raise AttributeError(name)


def _self_check() -> int:
    from xytd_cam.core.rpc_codec import decode_request, decode_response, encode_request, encode_response
    from xytd_cam.ui.contracts import TOOL_SPECS

    try:
        for tool_id, tool in TOOL_SPECS.items():
            for action in tool.actions:
                if not callable(getattr(tool.service, action, None)):
                    raise RuntimeError(f"{tool_id} 缺少动作 {action}。")
        request = ("makedwg", "load_context", (), {})
        payload = {"values": (None, True, 1)}
        if (decode_request(encode_request(*request)) != request
                or decode_response(encode_response(True, payload)) != (True, payload, "", "")):
            raise RuntimeError("RPC 编解码校验失败。")
    except Exception as exc:
        print(f"执行器自检失败：{exc}", file=sys.stderr)
        return 1
    sys.stdout.write("OK\n")
    return 0


def _run_rpc(request: Path, response: Path) -> int:
    import logging
    from contextlib import closing, suppress
    from xytd_cam.core.rpc_codec import decode_request, encode_response

    runtime = sys.modules[__name__]
    logger = logging.getLogger(__name__)
    try:
        runtime.setup_logging()
        tool_id, action, args, kwargs = decode_request(request.read_text(encoding="utf-8"))
        tool = runtime.TOOL_SPECS.get(tool_id)
        if tool is None:
            raise ValueError(f"未知的 RPC 工具：{tool_id}")
        if action not in tool.actions:
            raise ValueError(f"工具 {tool_id} 不支持 RPC 动作：{action}")
        with closing(runtime.GenesisClient()) as client:
            service = tool.service(client, **(tool.options or {}))
            result = getattr(service, action)(*args, **kwargs)
        text = encode_response(True, result)
    except Exception as exc:
        logger.exception("执行 RPC 请求失败")
        text = encode_response(False, error_type=type(exc).__name__, message=str(exc))

    if not response.name:
        logger.error("RPC 响应路径缺少文件名：%s", response)
        return 1
    pending = response.with_name(response.name + ".tmp")
    try:
        pending.write_text(text, encoding="utf-8")
        os.replace(pending, response)
    except (OSError, ValueError):
        logger.exception("写入 RPC 响应失败")
        with suppress(OSError, ValueError):
            pending.unlink(missing_ok=True)
        return 1
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = tuple(sys.argv[1:] if argv is None else argv)
    if args == ("--self-check",):
        return _self_check()
    if len(args) == 3 and args[0] == "--rpc" and all(arg and not arg.startswith("-") for arg in args[1:]):
        from pathlib import Path
        return _run_rpc(Path(args[1]), Path(args[2]))
    print("用法：XYTD_Runner --self-check 或 --rpc <请求文件> <响应文件>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
