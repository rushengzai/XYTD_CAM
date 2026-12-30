"""逐字核对钻带比例文本、文件名与预览，无需连接 Genesis。"""

import os
from pathlib import Path
import unittest
from unittest.mock import patch

from xytd_cam.modules.drl.basics import build_drill_filename, format_drill_scale
from xytd_cam.contracts import OutputDrlRequest
from xytd_cam.ui.tools.output_drl_window import OutputDrlWindow, format_drill_filename
from xytd_cam.ui.previews.preview_exports import _PreviewOutputDrlService
from xytd_cam.ui.widgets.window_utils import ensure_qt_app
from tests.temp_paths import temp_dir


# 以现有注册文本为准，保留浮点输入在第五位舍入边界两侧的表现。
_CASES = (
    (1.0, 1.0, "1.0000", "1.0000", "_.DRL"),
    (1.00001, 1.0003, "1.00001", "1.0003", " X+0.1Y+3.0.DRL"),
    (0.99999, 1.0, "0.99999", "1.0000", " X-0.1Y+0.0.DRL"),
    (1.0000049, 0.9999951, "1.0000", "1.0000", "_.DRL"),
    (1.0000051, 0.9999949, "1.00001", "0.99999", " X+0.1Y-0.1.DRL"),
    (0.999995, 1.000005, "0.99999", "1.00001", " X-0.1Y+0.1.DRL"),
    (1.000015, 1.000025, "1.00002", "1.00002", " X+0.2Y+0.2.DRL"),
    (0.999985, 0.999975, "0.99999", "0.99997", " X-0.1Y-0.3.DRL"),
    (0.9999951, 1.00004, "1.0000", "1.00004", " X+0.0Y+0.4.DRL"),
)


class DrillFilenamePreviewTests(unittest.TestCase):
    def test_registered_precision_and_legacy_names(self):
        for x, y, sx, sy, suffix in _CASES:
            with self.subTest(x=x, y=y):
                self.assertEqual((format_drill_scale(x), format_drill_scale(y)), (sx, sy))
                for formatter in (build_drill_filename, format_drill_filename):
                    self.assertEqual(formatter(" 2s42931a0-s ", " f01 ", x, y), "2S42931A0-S F01" + suffix)

    def test_live_preview_and_offline_service_match_registration(self):
        folder = Path(self.enterContext(temp_dir())).resolve()
        self.enterContext(patch.dict(os.environ, XYTD_THEME_PREFS_PATH=str(folder / "prefs.json"),
                                     XYTD_EXPORT_STATE_PATH=str(folder / "export.json")))
        app = ensure_qt_app()
        service = _PreviewOutputDrlService()
        context = service.load_context()
        window = OutputDrlWindow(service, context)
        self.addCleanup(app.processEvents)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        window._select_drill_layers()
        self.assertTrue(window.wait_for_idle())
        for spin in (window.x_scale_spin, window.y_scale_spin):
            self.assertEqual((spin.decimals(), spin.singleStep()), (5, 0.00001))
        for x, y, sx, sy, suffix in _CASES:
            with self.subTest(x=x, y=y):
                window._apply_preset(x, y)
                self.assertEqual((window.x_scale_spin.value(), window.y_scale_spin.value()), (float(sx), float(sy)))
                request = OutputDrlRequest(context.job, context.step, str(folder), window.get_selected_layers(),
                                           x_scale=x, y_scale=y)
                expected = tuple(f"{context.job.upper()} {layer}{suffix}" for layer in ("F01", "PTH", "NPTH"))
                self.assertEqual(service.run(request).exported_files, expected)
                self.assertEqual(window.preview_label.text(), "\n".join(expected))
                self.assertEqual(window.preview_label.toolTip(), window.preview_label.text())
