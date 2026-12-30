"""Phase 4 组 1 专项单测：图层/刀具长列表虚拟化、零内联样式与惰性动画。"""

from __future__ import annotations

import os
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QPoint, Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QWidget

from xytd_cam.contracts import (
    GerberLayerOption,
    LayerMeta,
    OutputDrlContext,
    OutputGerberContext,
    SlotTool,
)
from xytd_cam.ui.tools.drill_resize_rows import _ResizePreviewRow, _ToolCheckBox
from xytd_cam.ui.widgets.layer_controls import (
    LayerSelectCard,
    LayerSelectRow,
    _VirtualLayerListView,
    _VirtualRowProxy,
)
from xytd_cam.ui.theme.liquid_theme import get_theme_manager
from xytd_cam.ui.tools.output_drl_window import OutputDrlWindow
from xytd_cam.ui.tools.output_gerber_window import OutputGerberWindow
from xytd_cam.ui.theme.theme_palette import PRESET_TITANIUM, THEME_DARK, THEME_LIGHT, ThemeSpec
from xytd_cam.ui.theme.tokens import get_active_theme_spec
from xytd_cam.ui.widgets.window_utils import ensure_qt_app
from tests.temp_paths import temp_dir


def _make_layers(count: int, *, layer_type: str = "signal", prefix: str = "lyr") -> tuple[LayerMeta, ...]:
    types = ("signal", "solder_mask", "silk_screen", "drill") if layer_type == "mixed" else (layer_type,)
    return tuple(
        LayerMeta(f"{prefix}_{i:03d}", "board", types[i % len(types)], "top" if i % 2 == 0 else "bottom")
        for i in range(count)
    )


class Phase4VirtualListTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = ensure_qt_app()

    def setUp(self) -> None:
        self._widgets: list[QWidget] = []
        self._tmp = temp_dir()
        self.addCleanup(self._tmp.cleanup)
        env = patch.dict(
            os.environ,
            {
                "XYTD_EXPORT_STATE_PATH": str(Path(self._tmp.name) / "export_dir_state.json"),
                "XYTD_THEME_PREFS_PATH": str(Path(self._tmp.name) / "dock_prefs.json"),
            },
        )
        env.start()
        self.addCleanup(env.stop)
        self._orig_spec = get_active_theme_spec()
        self.addCleanup(self._restore_theme)

    def _restore_theme(self):
        if get_active_theme_spec() != self._orig_spec:
            get_theme_manager().apply_theme_spec(self._orig_spec, persist=False)

    def tearDown(self) -> None:
        for widget in reversed(self._widgets):
            try:
                if hasattr(widget, "wait_for_idle"):
                    widget.wait_for_idle()
                widget.close()
                widget.deleteLater()
            except RuntimeError:
                pass
        self._widgets.clear()
        self.app.processEvents()

    def _track(self, widget):
        self._widgets.append(widget)
        return widget

    def test_virtual_layer_card_150_layers_fast_and_o1_widgets(self) -> None:
        card = self._track(LayerSelectCard(None, "虚拟图层", enable_search=True, empty="无匹配图层"))
        card.resize(360, 420)
        card.show()
        self.app.processEvents()

        self.assertIsInstance(card.layers, _VirtualLayerListView)

        # 先灌入 10 层作为基准，再灌入 150 层验证内部 QWidget 数为常数 O(1) 且耗时 < 30ms
        layers_10 = _make_layers(10, layer_type="mixed")
        proxies_10 = card.populate(layers_10)  # factory=None 自动走纯虚拟化
        self.assertEqual(len(proxies_10), 10)
        self.assertTrue(all(isinstance(p, _VirtualRowProxy) and not isinstance(p, QWidget) for p in proxies_10.values()))
        widgets_at_10 = len(card.findChildren(QWidget))

        layers_150 = _make_layers(150, layer_type="mixed")
        t0 = time.perf_counter()
        proxies_150 = card.populate_virtual(layers_150, checked={"lyr_000", "lyr_005"})
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.app.processEvents()

        widgets_at_150 = len(card.findChildren(QWidget))
        self.assertEqual(widgets_at_150, widgets_at_10)
        self.assertLess(elapsed_ms, 30.0, f"150 层虚拟灌入耗时 {elapsed_ms:.2f}ms 超过 30ms")
        self.assertEqual(card.layers.count(), 150)
        self.assertEqual(card.selected_names(), ("lyr_000", "lyr_005"))
        self.assertTrue(proxies_150["lyr_000"].is_checked())
        proxies_150["lyr_001"].set_checked(True)
        proxies_150["lyr_001"]._refresh()
        self.assertEqual(card.selected_names(), ("lyr_000", "lyr_001", "lyr_005"))

        # 全选 / 清空
        card.select_all()
        self.assertEqual(len(card.selected_names()), 150)
        card.clear_selection()
        self.assertEqual(card.selected_names(), ())

    def test_virtual_layer_card_filter_shift_range_keyboard_and_themes(self) -> None:
        toggled: list[str] = []
        layers = (
            LayerMeta("gtl", "board", "signal", "top"),
            LayerMeta("gbl", "board", "signal", "bottom"),
            LayerMeta("gtl_aux", "board", "signal", "top"),
            LayerMeta("ct", "board", "solder_mask", "top"),
            LayerMeta("gtl_bot", "board", "signal", "bottom"),
            LayerMeta("gtl_dis", "board", "signal", "top"),
        )
        card = self._track(LayerSelectCard(None, "交互验证", enable_search=True, empty="未匹配图层"))
        card.resize(360, 320)
        card.populate_virtual(
            layers,
            on_toggle=toggled.append,
            enabled_resolver=lambda layer: layer.name != "gtl_dis",
            tooltip_resolver=lambda layer: f"提示:{layer.name}",
        )
        card.show()
        self.app.processEvents()

        # 过滤仅保留 gtl*（索引 0, 2, 4 可用，5 禁用；索引 1, 3 隐藏）
        card.filter_rows("gtl")
        self.assertFalse(card.layers.isHidden())
        self.assertTrue(card.empty.isHidden())
        self.assertTrue(card.layers.item(1).isHidden())
        self.assertTrue(card.layers.item(3).isHidden())
        self.assertFalse(card.layers.item(0).isHidden())

        # 点击第 0 行（gtl），再按 Shift 点击第 4 行（gtl_bot）：仅选中可见可用项 0, 2, 4，跳过隐藏项 1, 3
        vp = card.layers.viewport()
        r0 = card.layers.visualRect(card.layers._model.index(0, 0)).center()
        r4 = card.layers.visualRect(card.layers._model.index(4, 0)).center()
        QTest.mouseClick(vp, Qt.LeftButton, Qt.NoModifier, r0)
        self.assertEqual(card.selected_names(), ("gtl",))
        QTest.mouseClick(vp, Qt.LeftButton, Qt.ShiftModifier, r4)
        self.assertEqual(card.selected_names(), ("gtl", "gtl_aux", "gtl_bot"))
        self.assertNotIn("gbl", card.selected_names())
        self.assertNotIn("ct", card.selected_names())
        self.assertEqual(toggled, ["gtl", "gtl_aux", "gtl_bot"])

        # 键盘 Space / Enter 切换当前焦点行（第 4 行 gtl_bot）
        card.layers.setFocus()
        QTest.keyClick(card.layers, Qt.Key_Space)
        self.assertEqual(card.selected_names(), ("gtl", "gtl_aux"))
        QTest.keyClick(card.layers, Qt.Key_Return)
        self.assertEqual(card.selected_names(), ("gtl", "gtl_aux", "gtl_bot"))

        # 过滤无匹配项时显示空态
        card.filter_rows("not_found_xyz")
        self.assertTrue(card.layers.isHidden())
        self.assertFalse(card.empty.isHidden())
        card.filter_rows("")
        self.assertFalse(card.layers.isHidden())
        self.assertTrue(card.empty.isHidden())

        # 浅/深与自定义主题切换均正常重绘
        mgr = get_theme_manager()
        for spec in (
            ThemeSpec(mode=THEME_LIGHT),
            ThemeSpec(mode=THEME_DARK),
            ThemeSpec(mode=THEME_DARK, preset=PRESET_TITANIUM, accent="#2563EB"),
        ):
            mgr.apply_theme_spec(spec, persist=False)
            self.app.processEvents()
            self.assertFalse(card.grab().isNull())

    def test_output_drl_window_150_layers_virtualized_fast_and_o1_widgets(self) -> None:
        ctx_10 = OutputDrlContext("JOB10", "edit", ("edit",), _make_layers(10, layer_type="drill", prefix="drl"), "", "lt")
        win_10 = self._track(OutputDrlWindow(Mock(), ctx_10))
        widgets_10 = len(win_10._layer_card.findChildren(QWidget))

        layers_150 = _make_layers(150, layer_type="drill", prefix="drl")
        ctx_150 = OutputDrlContext("JOB150", "edit", ("edit",), layers_150, "", "lt")
        t0 = time.perf_counter()
        win_150 = self._track(OutputDrlWindow(Mock(), ctx_150))
        win_150._service.empty_drill_layers.return_value = ()
        build_ms = (time.perf_counter() - t0) * 1000.0
        win_150.show()
        self.app.processEvents()

        widgets_150 = len(win_150._layer_card.findChildren(QWidget))
        self.assertEqual(widgets_150, widgets_10)
        self.assertLess(build_ms, 200.0, f"OutputDrlWindow 150 层构造耗时 {build_ms:.2f}ms")
        self.assertTrue(all(isinstance(r, _VirtualRowProxy) for r in win_150._rows.values()))

        # 勾选 / 筛选 / 全选 / 清空闭环
        win_150._toggle_select("drl_000")
        self.assertEqual(win_150.get_selected_layers(), ("drl_000",))
        self.assertEqual(win_150.count_label.text(), "已选 1 / 150")

        win_150.search_input.setText("drl_01")
        visible = [i for i in range(win_150.layer_list.count()) if not win_150.layer_list.item(i).isHidden()]
        self.assertEqual(len(visible), 10)
        win_150.search_input.setText("")

        win_150._select_drill_layers()
        self.assertTrue(win_150.wait_for_idle())
        self.assertEqual(len(win_150.get_selected_layers()), 150)
        self.assertEqual(win_150.count_label.text(), "已选 150 / 150")

        win_150._clear_selection()
        self.assertEqual(win_150.get_selected_layers(), ())
        self.assertEqual(win_150.count_label.text(), "已选 0 / 150")

    def test_gerber_row_skips_redundant_repolish_and_layer_row_lazy_anims(self) -> None:
        # LayerSelectRow 的 4 个动画初始均为惰性 None
        plain_row = self._track(LayerSelectRow(None, "gtl", False, lambda _n: None, "lazyRow"))
        self.assertIsNone(plain_row._check_anim_obj)
        self.assertIsNone(plain_row._pop_anim_obj)
        self.assertIsNone(plain_row._hover_anim_obj)
        self.assertIsNone(plain_row._press_anim_obj)

        layers = _make_layers(40, layer_type="signal", prefix="sig")
        ctx = OutputGerberContext("JOBG", "edit", ("edit",), layers, "", "JOBG-")
        win = self._track(OutputGerberWindow(Mock(), ctx))
        with patch("xytd_cam.ui.tools.output_gerber_layout.repolish") as repolish_mock:
            win._select_board_layers()
            win._clear_selection()
            self.assertEqual(repolish_mock.call_count, 0)

        # 单独切换镜像 / 正负片时正常触发并更新文案与 chipTone
        row0 = win._rows["sig_000"]
        row0._mirror_btn.click()
        self.assertEqual(row0._mirror_btn.text(), "镜像")
        self.assertEqual(row0._mirror_btn.property("chipTone"), "purple")
        row0._polarity_btn.click()
        self.assertEqual(row0._polarity_btn.text(), "负片")
        self.assertEqual(row0._polarity_btn.property("chipTone"), "warn")

    def test_resize_preview_row_zero_inline_qss_and_120_tools_fast(self) -> None:
        box = self._track(_ToolCheckBox(False))
        self.assertIsNone(box._check_anim_obj)

        tools = [SlotTool(i + 1, "hole", 220 + (i % 7) * 5, 220 + (i % 7) * 5) for i in range(120)]
        host = self._track(QWidget())
        t0 = time.perf_counter()
        rows = [
            _ResizePreviewRow("f01", tool, True, lambda *_a: None, host, editable=True)
            for tool in tools
        ]
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(elapsed_ms, 500.0, f"120 把刀 _ResizePreviewRow 构建耗时 {elapsed_ms:.2f}ms")

        sample = rows[0]
        sample.resize(360, 40)
        sample.show()
        self.app.processEvents()
        self.assertEqual(sample.styleSheet(), "")
        self.assertIsNone(sample.check_box._check_anim_obj)
        self.assertFalse(sample.grab().isNull())

        # 警告态与深色切换均零内联 setStyleSheet
        sample.set_reason("孔距不足")
        self.assertEqual(sample.styleSheet(), "")
        get_theme_manager().apply_theme_spec(ThemeSpec(mode=THEME_DARK), persist=False)
        sample.apply_theme_style()
        self.app.processEvents()
        self.assertEqual(sample.styleSheet(), "")
        self.assertFalse(sample.grab().isNull())


if __name__ == "__main__":
    unittest.main()
