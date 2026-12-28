"""定位已保存的 ODB++ 轮廓，供单体图预览和批量拉边读取。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from xytd_cam.core.gateway_client import configured_genesis_dir


def find_profile_path(profile_root: Optional[Path], job: str, step: str) -> Optional[Path]:
    relative = Path(job) / "steps" / step / "profile"
    roots = [profile_root]
    if jobs := os.environ.get("XYTD_GENESIS_JOBS_DIR"):
        roots.extend((Path(jobs), Path(jobs) / "fw" / "jobs"))
    for root in roots:
        if root and (root / relative).is_file():
            return root / relative
    for root in (os.environ.get("GENESIS_DIR"), configured_genesis_dir(), "C:/genesis", "D:/genesis", "E:/genesis"):
        if root and (candidate := Path(root) / "fw" / "jobs" / relative).is_file():
            return candidate
    return None
