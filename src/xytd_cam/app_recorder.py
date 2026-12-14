"""独立需求采集器入口，支持离线预览。"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Optional, Sequence

if not __package__ and not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from xytd_cam.modules.recorder import RecorderService
from xytd_cam.ui.tokens import BRAND_NAME, RECORDER_VERSION

from xytd_cam.ui.window_utils import single_instance_guard

_MUTEX_NAME = "Local\\XYTD_CAM_Recorder"
_WINDOW_TITLE = f"Genesis 需求采集器 {RECORDER_VERSION} - {BRAND_NAME}"


def main(argv: Optional[Sequence[str]] = None) -> int:
    try:
        with single_instance_guard(_MUTEX_NAME, _WINDOW_TITLE) as first:
            if not first:
                return 0
            from xytd_cam.ui.recorder_window import RecorderWindow

            args = sys.argv[1:] if argv is None else argv
            if "--preview" in args:
                from xytd_cam.ui.preview import _PreviewRecorderService
                service = _PreviewRecorderService()
            else:
                service = RecorderService()
            RecorderWindow(service).show_modal()
            return 0
    except Exception as exc:
        logging.getLogger(__name__).exception("Genesis 需求采集器启动失败")
        from xytd_cam.ui.window_utils import show_error_dialog

        show_error_dialog("Genesis 需求采集器启动失败", str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
