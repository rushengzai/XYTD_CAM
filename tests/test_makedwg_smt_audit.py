"""贴片图双工艺层合并审计发现的 6 项缺陷回归与性能防退化测试。"""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest.mock import patch

from frame_fixture import genesis_dxf
from test_makedwg import FakeGenesis
from xytd_cam.modules.makedwg.rules import smt_process_key
from xytd_cam.modules.makedwg import MakeDwgService
from xytd_cam.modules.makedwg.publish import canvas_digest, drawing_digest
from xytd_cam.contracts import LayerMeta, MakeDwgContext, MakeDwgExportRequest
from xytd_cam.ui.tools.makedwg_smt_window import MakeDwgSmtWindow
from xytd_cam.ui.tools.makedwg_window import MakeDwgWindow
from xytd_cam.ui.widgets.window_utils import ensure_qt_app
from tests.temp_paths import temp_dir


class MakeDwgSmtAuditRegressionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = temp_dir()
        self.scratch = Path(self._tmp.name)
        self.enterContext(patch.dict(os.environ, TEMP=self._tmp.name))

    def tearDown(self):
        self._tmp.cleanup()

    def test_bug1_case_mismatch_between_step_and_matrix_layers_exports_and_cleans(self):
        cam = FakeGenesis()
        cam.list_steps = lambda _job: ("Edit",)
        cam.special_layers.update({"edit-smt-silk", "edit-smt-paste"})
        cam.contents["edit-smt-silk"] = ["#L 0 0 10 0 r10 P 0"]
        cam.contents["edit-smt-paste"] = ["#L 1 1 11 1 r10 P 0"]
        cam.export_names = ("edit-smt-silk.dxf",)
        cam.export_data = {"edit-smt-silk.dxf": genesis_dxf(layers=("edit-smt-silk", "edit-smt-paste"))}
        svc = MakeDwgService(cam, "JobX", "Edit", 42, frame_variant="smt")
        dig = canvas_digest("JobX", "Edit", (
            ("edit-smt-silk", tuple(cam.contents["edit-smt-silk"])),
            ("edit-smt-paste", tuple(cam.contents["edit-smt-paste"])),
        ))
        res = svc.export_dwg(MakeDwgExportRequest(
            job="JobX", step="Edit", output_layer="edit-smt-silk",
            output_layers=("edit-smt-silk", "edit-smt-paste"),
            output_dir=str(self.scratch), auto_sort=False, add_frame=False,
            frame_variant="smt", cleanup_after_export=True, canvas_digest=dig,
            created_layers=("edit-smt-silk", "edit-smt-paste"),
        ))
        self.assertTrue(res.ok and res.cleaned, res.message)
        self.assertEqual(res.deleted_layers, ("edit-smt-silk", "edit-smt-paste"))

    def test_bug2a_cleanup_prechecks_all_outputs_to_prevent_partial_deletion(self):
        cam = FakeGenesis()
        cam.special_layers.update({"edit-smt-silk", "edit-smt-paste"})
        cam.contents["edit-smt-silk"] = ["#L 0 0 10 0 r10 P 0"]
        cam.contents["edit-smt-paste"] = ["#L 1 1 11 1 r10 P 0"]
        cam.other_step_counts["edit-smt-paste"] = "5"
        cam.export_names = ("edit-smt-silk.dxf",)
        cam.export_data = {"edit-smt-silk.dxf": genesis_dxf(layers=("edit-smt-silk", "edit-smt-paste"))}
        svc = MakeDwgService(cam, "JobX", "edit", 42, frame_variant="smt")
        dig = canvas_digest("JobX", "edit", (
            ("edit-smt-silk", tuple(cam.contents["edit-smt-silk"])),
            ("edit-smt-paste", tuple(cam.contents["edit-smt-paste"])),
        ))
        res = svc.export_dwg(MakeDwgExportRequest(
            job="JobX", step="edit", output_layer="edit-smt-silk",
            output_layers=("edit-smt-silk", "edit-smt-paste"),
            output_dir=str(self.scratch), auto_sort=False, add_frame=False,
            frame_variant="smt", cleanup_after_export=True, canvas_digest=dig,
            created_layers=("edit-smt-silk", "edit-smt-paste"),
        ))
        self.assertTrue(res.ok and not res.cleaned, res.message)
        self.assertEqual(res.deleted_layers, ())
        self.assertTrue({"edit-smt-silk", "edit-smt-paste"} <= cam.special_layers)
        self.assertIn("edit-smt-paste", res.message)

    def test_bug2b_cleanup_blames_exact_modified_layer_when_paste_changes(self):
        cam = FakeGenesis()
        cam.special_layers.update({"edit-smt-silk", "edit-smt-paste", "edit-smt-frame"})
        cam.contents["edit-smt-silk"] = ["#L 0 0 10 0 r10 P 0"]
        cam.contents["edit-smt-paste"] = ["#L 1 1 11 1 r10 P 0"]
        cam.contents["edit-smt-frame"] = ["#L 0 0 50 0 r10 P 0"]
        cam.export_names = ("edit-smt-silk.dxf",)
        cam.export_data = {"edit-smt-silk.dxf": genesis_dxf(layers=("edit-smt-silk", "edit-smt-paste"))}
        svc = MakeDwgService(cam, "JobX", "edit", 42, frame_variant="smt")
        dig = canvas_digest("JobX", "edit", (
            ("edit-smt-silk", tuple(cam.contents["edit-smt-silk"])),
            ("edit-smt-paste", tuple(cam.contents["edit-smt-paste"])),
        ))
        fdig = drawing_digest("JobX", "edit", "edit-smt-frame", tuple(cam.contents["edit-smt-frame"]))
        orig_checked = cam.checked_com

        def mutate_paste(cmd, **kw):
            out = orig_checked(cmd, **kw)
            if cmd == "delete_layer" and kw.get("layer") == "edit-smt-frame":
                cam.contents["edit-smt-paste"].append("#L 9 9 19 9 r10 P 0")
            return out

        cam.checked_com = mutate_paste
        res = svc.export_dwg(MakeDwgExportRequest(
            job="JobX", step="edit", output_layer="edit-smt-silk",
            output_layers=("edit-smt-silk", "edit-smt-paste"),
            output_dir=str(self.scratch), auto_sort=False, add_frame=False,
            frame_variant="smt", cleanup_after_export=True, canvas_digest=dig,
            frame_digest=fdig, created_layers=("edit-smt-silk", "edit-smt-paste", "edit-smt-frame"),
        ))
        self.assertTrue(res.ok and not res.cleaned, res.message)
        self.assertIn("edit-smt-paste 导出后已变化", res.message)
        self.assertNotIn("edit-smt-silk 导出后已变化", res.message)

    def test_bug5_dxf_validation_checks_declared_layers_and_entities(self):
        cam = FakeGenesis()
        cam.special_layers.update({"edit-smt-silk", "edit-smt-paste"})
        cam.contents["edit-smt-silk"] = ["#L 0 0 10 0 r10 P 0"]
        cam.contents["edit-smt-paste"] = ["#L 1 1 11 1 r10 P 0"]
        cam.export_names = ("edit-smt-silk.dxf",)
        svc = MakeDwgService(cam, "JobX", "edit", 42, frame_variant="smt")
        req = MakeDwgExportRequest(
            job="JobX", step="edit", output_layer="edit-smt-silk",
            output_layers=("edit-smt-silk", "edit-smt-paste"),
            output_dir=str(self.scratch), auto_sort=False, add_frame=False, frame_variant="smt",
        )
        # 1) 缺少 LAYER 表声明必须失败。
        cam.export_data = {"edit-smt-silk.dxf": genesis_dxf(layers=("edit-smt-silk",))}
        missing = svc.export_dwg(req)
        self.assertFalse(missing.ok)
        self.assertIn("独立图层属性", missing.message)
        # 2) LAYER 表已声明但 ENTITIES 中实体未落到对应层必须失败。
        cam.export_data = {"edit-smt-silk.dxf": genesis_dxf(layers=("edit-smt-silk", "edit-smt-paste"),
                                                            entity_layers=("edit-smt-silk",))}
        empty_ent = svc.export_dwg(req)
        self.assertFalse(empty_ent.ok)
        self.assertIn("缺少实体图元", empty_ent.message)
        self.assertIn("edit-smt-paste", empty_ent.message)
        # 3) 非法源层调用 smt_process_key 抛出清晰 ValueError。
        with self.assertRaisesRegex(ValueError, "固定源层"):
            smt_process_key("gtl")

    def test_opt_unframed_cleanup_avoids_redundant_features_reads(self):
        cam = FakeGenesis()
        cam.special_layers.update({"edit-smt-silk", "edit-smt-paste"})
        cam.contents["edit-smt-silk"] = ["#L 0 0 10 0 r10 P 0"]
        cam.contents["edit-smt-paste"] = ["#L 1 1 11 1 r10 P 0"]
        cam.export_names = ("edit-smt-silk.dxf",)
        cam.export_data = {"edit-smt-silk.dxf": genesis_dxf(layers=("edit-smt-silk", "edit-smt-paste"))}
        reads = []
        orig_text = cam.do_info_text

        def spy(args, units="mm"):
            if "FEATURES" in args:
                reads.append(args)
            return orig_text(args, units=units)

        cam.do_info_text = spy
        svc = MakeDwgService(cam, "JobX", "edit", 42, frame_variant="smt")
        dig = canvas_digest("JobX", "edit", (
            ("edit-smt-silk", tuple(cam.contents["edit-smt-silk"])),
            ("edit-smt-paste", tuple(cam.contents["edit-smt-paste"])),
        ))
        res = svc.export_dwg(MakeDwgExportRequest(
            job="JobX", step="edit", output_layer="edit-smt-silk",
            output_layers=("edit-smt-silk", "edit-smt-paste"),
            output_dir=str(self.scratch), auto_sort=False, add_frame=False,
            frame_variant="smt", cleanup_after_export=True, canvas_digest=dig,
            created_layers=("edit-smt-silk", "edit-smt-paste"),
        ))
        self.assertTrue(res.ok and res.cleaned, res.message)
        self.assertEqual(len(reads), 4)

    def test_bug3_and_bug4_ui_rules_filter_and_export_busy_text(self):
        ensure_qt_app()
        with patch.dict(os.environ, {
            "XYTD_EXPORT_STATE_PATH": str(self.scratch / "export_dir_state.json"),
            "XYTD_THEME_PREFS_PATH": str(self.scratch / "dock_prefs.json"),
        }):
            class _Svc:
                def load_context(self, resume_keys=()):
                    return MakeDwgContext("JobX", "edit", (
                        LayerMeta("gko", "board", "rout", "none"),
                        LayerMeta("gtl", "board", "signal", "top"),
                        LayerMeta("gw-gtp", "board", "solder_paste", "top"),
                        LayerMeta("gw-gto", "board", "silk_screen", "top"),
                        LayerMeta("edit-smt-silk", "misc", "signal", "none"),
                        LayerMeta("edit-smt-paste", "misc", "signal", "none"),
                    ), ("edit",))

            # BUG-4：单体图规则弹窗必须过滤 edit-smt-silk 与 edit-smt-paste。
            dwg_win = MakeDwgWindow(_Svc())
            seen = []

            class _FakeRulesDialog:
                def __init__(self, _parent, _rules, layers):
                    seen.extend(item.name for item in layers)

                def show_modal(self):
                    return 0

                def deleteLater(self):
                    pass

            try:
                with patch("xytd_cam.ui.tools.makedwg_panels.LayerRulesDialog", _FakeRulesDialog):
                    dwg_win._open_rules()
                self.assertNotIn("edit-smt-silk", seen)
                self.assertNotIn("edit-smt-paste", seen)
            finally:
                dwg_win.close()

            # BUG-3：导出状态栏显示真实导出文件名而非斜杠拼接串。
            smt_win = MakeDwgSmtWindow(_Svc())
            try:
                smt_win._generated_layers = ("edit-smt-silk", "edit-smt-paste")
                smt_win._generated_layer = "edit-smt-silk"
                smt_win._sync_stage_ui()
                smt_win.dir_card.path_input.setText(str(self.scratch))
                statuses = []
                orig_busy = smt_win._set_busy

                def spy_busy(busy, status_text="", *, action=""):
                    statuses.append((busy, status_text, action))
                    return orig_busy(busy, status_text, action=action)

                smt_win._set_busy = spy_busy
                with patch.object(smt_win, "run_async", lambda *_a, **_kw: None):
                    smt_win._on_export_dwg()
                self.assertEqual(statuses, [(True, "正在导出 JOBX-贴片图.dxf…", "export")])
            finally:
                smt_win.close()


if __name__ == "__main__":
    unittest.main()
