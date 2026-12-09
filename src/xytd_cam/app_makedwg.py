"""跑单体图入口，使用 --preview 离线预览。"""

from __future__ import annotations

import logging
import sys
from contextlib import closing
from pathlib import Path

if not __package__ and not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.core.logging_utils import setup_logging
from xytd_cam.modules.makedwg import MakeDwgService
from xytd_cam.ui.makedwg_window import MakeDwgWindow, _PreviewMockService
from xytd_cam.ui.window_utils import show_error_dialog


def main() -> int:
    if "--preview" in sys.argv:
        MakeDwgWindow(_PreviewMockService()).show()
        return 0
    try:
        setup_logging()
        with closing(GenesisClient()) as client:
            service = MakeDwgService(client)
            context = service.load_context()
            MakeDwgWindow(service, context).show()
    except Exception as exc:
        logging.getLogger("xytd_cam.app_makedwg").exception("单体图程序运行失败")
        show_error_dialog("跑单体图启动失败", str(exc))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
