"""QSS 图标缓存目录的优先级、隔离及降级。"""

import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tests.temp_paths import temp_dir
from xytd_cam.ui.theme import vector_icons


class IconCacheTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(temp_dir()))
        self.local = self.root / "local"
        self.override = self.root / "override"
        self.enterContext(patch.dict(os.environ, {
            "XYTD_ICON_CACHE_DIR": str(self.override),
            "LOCALAPPDATA": str(self.local),
        }))
        self.enterContext(patch.object(vector_icons.tempfile, "gettempdir", return_value=str(self.root)))
        self.enterContext(patch.object(vector_icons, "_ARROW_CACHE", {}))
        self.enterContext(patch.object(vector_icons, "os", SimpleNamespace(name="nt", environ=os.environ)))

    def test_override_and_windows_default_isolate_rendered_icons(self):
        with patch.object(vector_icons, "render_vector_pixmap") as render:
            render.return_value.save.side_effect = lambda path, fmt: Path(path).touch()
            custom = vector_icons.ensure_qss_arrow_icons("light")
            self.assertEqual(len(custom), 6)
            self.assertTrue(all(Path(p).is_relative_to(self.override) for p in custom.values()))
            self.assertFalse(self.local.exists())
            os.environ["XYTD_ICON_CACHE_DIR"] = ""
            default = vector_icons.ensure_qss_arrow_icons("light")
            expected = self.local / "XYTD_CAM/cache/icons_v3"
            self.assertEqual(len(default), 6)
            self.assertTrue(all(Path(p).is_relative_to(expected) for p in default.values()))
        self.assertFalse((self.root / "xytd_cam_icons_v3").exists())

    def test_unusable_directories_fall_back_and_total_failure_is_nonfatal(self):
        self.override.touch()
        self.assertEqual(vector_icons._resolve_icon_cache_root(), self.local / "XYTD_CAM/cache/icons_v3")
        self.local = self.root / "blocked"
        os.environ["LOCALAPPDATA"] = str(self.local)
        self.local.touch()
        fallback = self.root / "xytd_cam_icons_v3"
        self.assertEqual(vector_icons._resolve_icon_cache_root(), fallback)
        fallback.touch()
        self.assertEqual(vector_icons.ensure_qss_arrow_icons("light"), {})
