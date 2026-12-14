"""在 Genesis 管道中执行单个无头 RPC 事务。"""

from __future__ import annotations

import logging
import os
import sys
from contextlib import closing, suppress
from pathlib import Path
from typing import Callable, NamedTuple, Optional, Sequence, Tuple

if not __package__ and not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.core.logging_utils import setup_logging
from xytd_cam.core.rpc_codec import decode_request, decode_response, encode_request, encode_response
from xytd_cam.modules.add_mark_smt import AddMarkSmtService
from xytd_cam.modules.align_frame import AlignFrameService
from xytd_cam.modules.delete_dup_hole import DeleteDupHoleService
from xytd_cam.modules.endhole import EndholeService
from xytd_cam.modules.fengbian import FengbianService
from xytd_cam.modules.gold_area import GoldAreaService
from xytd_cam.modules.line_check import LineCheckService
from xytd_cam.modules.makedwg import MakeDwgService
from xytd_cam.modules.netlist_compare import NetlistCompareService
from xytd_cam.modules.output_drl import OutputDrlService
from xytd_cam.modules.output_dxf import OutputDxfService
from xytd_cam.modules.output_gerber import OutputGerberService
from xytd_cam.modules.output_tgz import OutputTgzService
from xytd_cam.modules.slot_add_one import SlotAddOneService
from xytd_cam.modules.stretch_edge import StretchEdgeService

_LOGGER = logging.getLogger(__name__)


class _Tool(NamedTuple):
    service: Callable[..., object]
    actions: Tuple[str, ...]
    mode: str = ""


_RUN_ACTIONS = ("load_context", "run")
_TOOLS = {
    "makedwg": _Tool(MakeDwgService, (*_RUN_ACTIONS, "export_dwg")),
    "fengbian_2l": _Tool(FengbianService, _RUN_ACTIONS, "2l"),
    "fengbian_4l": _Tool(FengbianService, _RUN_ACTIONS, "4l"),
    "output_tgz": _Tool(OutputTgzService, _RUN_ACTIONS),
    "output_dxf": _Tool(OutputDxfService, _RUN_ACTIONS),
    "output_gerber": _Tool(OutputGerberService, _RUN_ACTIONS),
    "output_drl": _Tool(OutputDrlService, _RUN_ACTIONS),
    "endhole": _Tool(EndholeService, ("load_context", "load_tools", "apply")),
    "align_frame": _Tool(AlignFrameService, _RUN_ACTIONS),
    "add_mark_smt": _Tool(AddMarkSmtService, _RUN_ACTIONS),
    "stretch_edge": _Tool(StretchEdgeService, _RUN_ACTIONS),
    "gold_area": _Tool(GoldAreaService, ("load_context", "compute")),
    "netlist_compare": _Tool(NetlistCompareService, _RUN_ACTIONS),
    "slot_add_one": _Tool(SlotAddOneService, ("load_context", "load_tools", "apply")),
    "delete_dup_hole": _Tool(DeleteDupHoleService, _RUN_ACTIONS),
    "line_check": _Tool(LineCheckService, (*_RUN_ACTIONS, "locate", "close_results")),
}


def _self_check() -> int:
    try:
        for tool_id, tool in _TOOLS.items():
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
    try:
        setup_logging()
        tool_id, action, args, kwargs = decode_request(request.read_text(encoding="utf-8"))
        tool = _TOOLS.get(tool_id)
        if tool is None:
            raise ValueError(f"未知的 RPC 工具：{tool_id}")
        if action not in tool.actions:
            raise ValueError(f"工具 {tool_id} 不支持 RPC 动作：{action}")
        with closing(GenesisClient()) as client:
            service = tool.service(client, **({"mode": tool.mode} if tool.mode else {}))
            result = getattr(service, action)(*args, **kwargs)
        text = encode_response(True, result)
    except Exception as exc:
        _LOGGER.exception("执行 RPC 请求失败")
        text = encode_response(False, error_type=type(exc).__name__, message=str(exc))

    if not response.name:
        _LOGGER.error("RPC 响应路径缺少文件名：%s", response)
        return 1
    pending = response.with_name(response.name + ".tmp")
    try:
        pending.write_text(text, encoding="utf-8")
        os.replace(pending, response)
    except (OSError, ValueError):
        _LOGGER.exception("写入 RPC 响应失败")
        with suppress(OSError, ValueError):
            pending.unlink(missing_ok=True)
        return 1
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = tuple(sys.argv[1:] if argv is None else argv)
    if args == ("--self-check",):
        return _self_check()
    if len(args) == 3 and args[0] == "--rpc" and all(arg and not arg.startswith("-") for arg in args[1:]):
        return _run_rpc(Path(args[1]), Path(args[2]))
    print("用法：XYTD_Runner --self-check 或 --rpc <请求文件> <响应文件>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
