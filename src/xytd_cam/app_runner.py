"""统一运行 Genesis 子模块，支持 --preview 离线预览。"""

from __future__ import annotations

import logging
import sys
from contextlib import closing
from pathlib import Path
from typing import Optional, Sequence, Tuple

if not __package__ and not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.core.logging_utils import setup_logging
from xytd_cam.modules.add_mark_smt import AddMarkSmtService
from xytd_cam.modules.align_frame import AlignFrameService
from xytd_cam.modules.endhole import EndholeService
from xytd_cam.modules.fengbian import FengbianService
from xytd_cam.modules.makedwg import MakeDwgService
from xytd_cam.modules.output_drl import OutputDrlService
from xytd_cam.modules.output_dxf import OutputDxfService
from xytd_cam.modules.output_gerber import OutputGerberService
from xytd_cam.modules.output_tgz import OutputTgzService
from xytd_cam.modules.stretch_edge import StretchEdgeService
from xytd_cam.ui.contracts import FengbianRequest

_FENGBIAN_MODES = {"fengbian_2l": "2l", "fengbian_4l": "4l"}


def parse_args(argv: Sequence[str]) -> Tuple[str, bool]:
    args = [arg.strip() for arg in argv]
    tool_id = next((arg.lower() for arg in args if arg and not arg.startswith("-")), "")
    return tool_id, "--preview" in args


def _show_error(title: str, message: str) -> None:
    from xytd_cam.ui.window_utils import show_error_dialog

    show_error_dialog(title, message)


def _load_window(tool_id: str):
    if tool_id == "add_mark_smt":
        from xytd_cam.ui.add_mark_smt_window import AddMarkSmtWindow, _PreviewAddMarkSmtService
        return AddMarkSmtWindow, _PreviewAddMarkSmtService
    if tool_id == "align_frame":
        from xytd_cam.ui.align_frame_window import AlignFrameWindow, _PreviewAlignFrameService
        return AlignFrameWindow, _PreviewAlignFrameService
    if tool_id == "output_tgz":
        from xytd_cam.ui.output_tgz_window import OutputTgzWindow, _PreviewOutputTgzService
        return OutputTgzWindow, _PreviewOutputTgzService
    if tool_id == "output_dxf":
        from xytd_cam.ui.output_dxf_window import OutputDxfWindow, _PreviewOutputDxfService
        return OutputDxfWindow, _PreviewOutputDxfService
    if tool_id == "output_gerber":
        from xytd_cam.ui.output_gerber_window import OutputGerberWindow, _PreviewOutputGerberService
        return OutputGerberWindow, _PreviewOutputGerberService
    if tool_id == "output_drl":
        from xytd_cam.ui.output_drl_window import OutputDrlWindow, _PreviewOutputDrlService
        return OutputDrlWindow, _PreviewOutputDrlService
    if tool_id == "endhole":
        from xytd_cam.ui.endhole_window import EndholeWindow, _PreviewEndholeService
        return EndholeWindow, _PreviewEndholeService
    if tool_id == "stretch_edge":
        from xytd_cam.ui.stretch_edge_window import StretchEdgeWindow, _PreviewStretchEdgeService
        return StretchEdgeWindow, _PreviewStretchEdgeService
    if tool_id == "makedwg":
        from xytd_cam.ui.makedwg_window import MakeDwgWindow, _PreviewMockService
        return MakeDwgWindow, _PreviewMockService
    from xytd_cam.ui.fengbian_window import FengbianWindow, _PreviewFengbianService
    return FengbianWindow, _PreviewFengbianService


def main(argv: Optional[Sequence[str]] = None) -> int:
    tool_id, preview = parse_args(sys.argv[1:] if argv is None else argv)
    mode = _FENGBIAN_MODES.get(tool_id)
    services = {
        "makedwg": MakeDwgService, "output_tgz": OutputTgzService, "output_dxf": OutputDxfService,
        "output_gerber": OutputGerberService, "output_drl": OutputDrlService, "endhole": EndholeService,
        "align_frame": AlignFrameService, "add_mark_smt": AddMarkSmtService,
        "stretch_edge": StretchEdgeService,
    }
    if tool_id not in services and mode is None:
        _show_error("模块启动失败", f"未知模块：{tool_id or '(空)'}")
        return 1
    try:
        if preview:
            window, preview_service = _load_window(tool_id)
            window(preview_service(mode) if mode is not None else preview_service()).show()
            return 0

        setup_logging()
        with closing(GenesisClient()) as client:
            if mode is not None:
                fengbian = FengbianService(client, mode=mode)
                context = fengbian.load_context()
                if not context.missing_layers:
                    result = fengbian.run(FengbianRequest(context.job, context.step, context.mode))
                    if not result.ok:
                        _show_error(context.title, result.message)
                        return 1
                    return 0
                service = fengbian
            else:
                service = services[tool_id](client)
                context = service.load_context()
            window, _ = _load_window(tool_id)
            window(service, context).show()
    except Exception as exc:
        logging.getLogger(__name__).exception("模块 %s 启动失败", tool_id)
        _show_error("模块启动失败", str(exc))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
