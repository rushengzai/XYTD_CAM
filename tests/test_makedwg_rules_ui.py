"""单体图规则草稿、双主题窗口及任务恢复。"""
from dataclasses import replace
from unittest.mock import patch

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QFileDialog, QLineEdit

from test_makedwg_rules import RuleCase
from xytd_cam.modules.makedwg.rules import Material, load_rules, write_rules
from xytd_cam.contracts import LayerMeta, MakeDwgResult
from xytd_cam.ui.theme.liquid_theme import get_theme_manager
from xytd_cam.ui.tools.makedwg_rules_dialog import LayerRulesDialog, _ChooseRows
from xytd_cam.ui.tools.makedwg_window import MakeDwgWindow, MakeDwgLayoutPreviewDialog
from xytd_cam.ui.previews.preview import _PreviewMockService
from xytd_cam.ui.theme.tokens import COLORS, get_active_theme
from xytd_cam.ui.widgets.window_utils import ensure_qt_app


class RuleWindowTests(RuleCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_qt_app()

    def setUp(self):
        super().setUp()
        self.service = _PreviewMockService()
        self.progress = {}
        self.win = MakeDwgWindow(self.service, progress=self.progress)
        self.addCleanup(self._dispose, self.win)

    def _dispose(self, widget):
        widget.wait_for_idle()
        widget.close()
        widget.deleteLater()
        from PyQt5.QtCore import QEvent
        self.app.sendPostedEvents(widget, QEvent.DeferredDelete)

    def test_rules_button_has_no_lingering_border_after_modal_click(self):
        def accept_dialog(dialog):
            QTimer.singleShot(0, dialog.accept)
            return dialog.exec_()

        self.win.show()
        self.win.activateWindow()
        self.app.processEvents()
        button = self.win.btn_rules
        with patch.object(LayerRulesDialog, "show_modal", accept_dialog):
            QTest.mouseClick(button, Qt.LeftButton)
        self.win.activateWindow()
        QTest.mouseMove(self.win.search_input)
        self.app.processEvents()
        self.assertTrue(button.hasFocus())
        image = button.grab().toImage()
        self.assertEqual(image.pixelColor(image.width() // 2, 0).name(), COLORS.border_strong.lower())

    def test_rule_headers_stay_still_and_only_current_cell_has_focus(self):
        manager = get_theme_manager()
        self.addCleanup(manager.apply_theme, get_active_theme(), persist=False)
        dlg = LayerRulesDialog(self.win, self.rules, [])
        self.addCleanup(dlg.close)
        dlg.resize(700, 450)
        dlg.show()
        dlg.activateWindow()
        for theme in ("light", "dark"):
            manager.apply_theme(theme, persist=False)
            for tab, table in enumerate((dlg.standard, dlg.materials)):
                with self.subTest(theme=theme, tab=tab):
                    dlg.tabs.setCurrentIndex(tab)
                    table.clearSelection()
                    table.setFocus()
                    self.app.processEvents()
                    view = table.viewport()
                    first = table.visualItemRect(table.item(0, 1))
                    next_cell = table.visualItemRect(table.item(0, 2))
                    before = view.grab(next_cell).toImage()
                    QTest.mouseClick(view, Qt.LeftButton, pos=first.center())
                    self.assertEqual(table.currentItem(), table.item(0, 1))
                    self.assertEqual(view.grab(next_cell).toImage(), before)
                    focused = view.grab(first).toImage()
                    self.assertEqual(focused.pixelColor(0, focused.height() // 2).name(),
                                     COLORS.brand_primary.lower())
                    header = table.horizontalHeader().viewport()
                    pos = next_cell.center()
                    pos.setY(header.rect().center().y())
                    normal = header.grab().toImage()
                    QTest.mousePress(header, Qt.LeftButton, pos=pos)
                    pressed = header.grab().toImage()
                    QTest.mouseRelease(header, Qt.LeftButton, pos=pos)
                    self.assertEqual(pressed, normal)
                    self.assertEqual(table.currentItem(), table.item(0, 1))
                    self.assertFalse(table.findChildren(QLineEdit))
        self.assertEqual(dlg._draft(), self.rules)

    def test_rule_name_edit_and_move_use_the_clicked_row(self):
        dlg = LayerRulesDialog(self.win, self.rules, [])
        self.addCleanup(dlg.close)
        dlg.show()
        dlg.activateWindow()
        self.app.processEvents()
        table = dlg.standard
        self.assertGreater(table.columnWidth(1), table.columnWidth(2))
        pos = table.visualItemRect(table.item(1, 2)).center()
        QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=pos)
        QTest.mouseDClick(table.viewport(), Qt.LeftButton, pos=pos)
        editor = table.findChild(QLineEdit)
        editor.setText("新名称")
        QTest.keyClick(editor, Qt.Key_Return)
        self.app.processEvents()
        table.move_current(-1)
        self.assertEqual(dlg._draft().standard[0], replace(self.rules.standard[1], title="新名称"))
        dlg.tabs.setCurrentIndex(1)
        table = dlg.materials
        pos = table.visualItemRect(table.item(0, 1)).center()
        QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=pos)
        QTest.keyClick(table, Qt.Key_F2)
        editor = table.findChild(QLineEdit)
        editor.setText("补强板")
        QTest.keyClick(editor, Qt.Key_Return)
        self.app.processEvents()
        self.assertEqual(dlg._draft().materials[0].title, "补强板")
        self.assertEqual(load_rules(), self.rules)

    def test_narrow_themes_order_and_auto_names(self):
        manager = get_theme_manager()
        self.addCleanup(manager.apply_theme, get_active_theme(), persist=False)
        dlg = LayerRulesDialog(self.win, self.rules, self.win._layers)
        self.addCleanup(dlg.close)
        dlg.resize(700, 450)
        dlg.show()
        for theme in ("light", "dark"):
            manager.apply_theme(theme, persist=False)
            self.app.processEvents()
            self.assertEqual(dlg.width(), 700)
            self.assertTrue(dlg.btn_ok.isVisible())
            self.assertFalse(dlg.grab().isNull())
        dlg.standard.selectRow(1)
        dlg.standard.move_current(-1)
        self.assertEqual(dlg._draft().standard[0].title, "反面线路")
        dlg.tabs.setCurrentIndex(1)
        self.assertTrue(dlg.materials.isVisible())
        table = dlg.materials
        i = table.append_rule(Material("钢片", "", "", ""))
        table.item(i, 2).setText("gp")
        self.assertEqual(table.item(i, 4).text(), "gp-b")
        table.item(i, 3).setText("steel_top")
        table.item(i, 2).setText("steel")
        self.assertEqual(table.item(i, 3).text(), "steel_top")
        self.assertEqual(table.item(i, 4).text(), "steel-b")
        table.item(i, 4).setText("b-fr4")
        dlg._save()
        self.assertTrue(dlg.isVisible())
        self.assertEqual(load_rules(), self.rules)
        table.item(i, 4).setText("steel-b")
        dlg.btn_ok.click()
        self.assertEqual(load_rules().materials[i].top, "steel_top")
        self.assertEqual(load_rules().standard[0].title, "反面线路")

    def test_add_from_job_and_replace_import_only_affect_draft(self):
        layers = [LayerMeta(n) for n in ("gtl", "pi-t", "pi-b", "b-fr4")]
        dialog = LayerRulesDialog(self.win, self.rules, layers)
        self.addCleanup(dialog.close)
        dialog.tabs.setCurrentIndex(1)

        def choose(dlg):
            self.assertEqual([layer.name for layer in dlg.rows], ["pi-t", "pi-b"])
            for key in dlg.rows:
                dlg._toggle(key)
            return dlg.Accepted
        with patch.object(_ChooseRows, "show_modal", choose):
            dialog._from_job()
        self.assertEqual(dialog._draft().materials[-1], Material("pi", "pi", "pi-t", "pi-b"))
        self.assertEqual(load_rules(), self.rules)
        incoming = replace(self.rules, standard=self.rules.standard[::-1], bottom_title="背面")
        path = self.root / "shared.json"
        write_rules(path, incoming)

        def choose_replace(dlg):
            dlg.mode.setCurrentIndex(1)
            return dlg.Accepted
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")), \
                patch.object(_ChooseRows, "show_modal", choose_replace):
            dialog._import()
        self.assertEqual(dialog._draft(), incoming)
        dialog.reject()
        self.assertEqual(load_rules(), self.rules)

    def test_switch_member_rename_reset_and_cancel(self):
        self.win._rules = replace(self.rules, materials=(Material("FR4补强", "fr4", "fr4-t", "fr4-b"),))
        req = self.win._build_request(["gtl", "fr4-b", "steel"])
        preview = self.service.preview_layout(req)
        dlg = MakeDwgLayoutPreviewDialog(self.win, preview=preview, request=req,
                                         preview_fn=self.service.preview_layout)
        self.addCleanup(dlg.close)
        dlg.show()
        tree = dlg.editor.tree
        self.assertEqual(tree.topLevelItemCount(), 3)
        self.assertIn("未配置 1", dlg.editor.summary.text())
        tree.itemWidget(tree.topLevelItem(1), 2).setCurrentIndex(4)
        dlg._refresh_preview()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(tree.topLevelItemCount(), 2)
        group = tree.topLevelItem(1)
        self.assertEqual(group.childCount(), 2)
        arrow = tree.visualItemRect(group).center()
        arrow.setX(tree.indentation() // 2)
        QTest.mouseClick(tree.viewport(), Qt.LeftButton, pos=arrow)
        self.assertTrue(group.isExpanded())
        self.assertFalse(tree.selectedItems())
        tree.itemWidget(group.child(0), 2).setCurrentIndex(3)
        dlg._refresh_preview()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual([u.title for u in dlg.canvas._preview.units], ["正面线路", "正面辅料", "反面辅料"])
        name = tree.itemWidget(tree.topLevelItem(0), 1)
        name.setFocus()
        name.setText("定制名称")
        QTest.keyClick(name, Qt.Key_Return)
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg.canvas._preview.labels[0].text, "定制名称")
        tree.itemWidget(tree.topLevelItem(0), 2).setCurrentIndex(1)
        dlg._refresh_preview()
        self.assertTrue(dlg.wait_for_idle())
        self.assertTrue(dlg.canvas._preview.cells[0].mirrored)
        self.assertEqual(dlg.canvas._preview.labels[0].text, "定制名称")
        dlg._reset_units()
        dlg._refresh_preview()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg.canvas._preview, preview)
        dlg.reject()
        self.assertFalse(self.win._overrides)

    def test_preview_collapses_label_params_and_rules_footer_keeps_two_buttons(self):
        from PyQt5.QtWidgets import QPushButton

        rules_dlg = LayerRulesDialog(self.win, self.rules, [])
        self.addCleanup(rules_dlg.close)
        footer = rules_dlg.layout().itemAt(rules_dlg.layout().count() - 1).layout()
        footer_buttons = [
            footer.itemAt(i).widget() for i in range(footer.count())
            if isinstance(footer.itemAt(i).widget(), QPushButton)
        ]
        self.assertEqual([btn.text() for btn in footer_buttons], ["取消", "保存"])

        req = self.win._build_request(["gtl"])
        preview = self.service.preview_layout(req)
        dlg = MakeDwgLayoutPreviewDialog(self.win, preview=preview, request=req,
                                         preview_fn=self.service.preview_layout)
        self.addCleanup(dlg.close)
        self.assertTrue(dlg.editor._label_params_reveal.is_revealed())
        self.assertFalse(dlg.editor.label_params_box.isHidden())
        dlg.editor.toggle.set_checked(False)
        dlg.editor._toggle(False, notify=False)
        self.assertFalse(dlg.editor._label_params_reveal.is_revealed())
        self.assertTrue(dlg.editor.label_params_box.isHidden())
        self.assertFalse(dlg.editor.height_spin.isEnabled())
        self.assertFalse(dlg.editor.gap_spin.isEnabled())

    def test_progress_rules_relabel_and_export_guard(self):
        def tune(dlg):
            dlg.editor._update("gtl", title="覆铜")
            dlg.editor.height_spin.setValue(2.5)
            dlg._on_apply()
            self.assertTrue(dlg.wait_for_idle())
            return dlg.result()
        self.win._toggle_layer("gtl")
        with patch.object(MakeDwgLayoutPreviewDialog, "show_modal", tune):
            self.win._on_preview_layout()
            self.assertTrue(self.win.wait_for_idle())
        self.assertEqual(self.win._options.label_height_mm, 2.5)
        req = self.win._build_request(["gtl"])
        preview = self.service.preview_layout(req)
        self.assertEqual(preview.labels[0].text, "覆铜")
        generated = MakeDwgResult(True, "edit-dwg", units=preview.units, labels=preview.labels)
        with patch.object(self.service, "run", return_value=generated):
            self.win._on_confirm()
            self.assertTrue(self.win.wait_for_idle())
        self.win.close()
        ctx = self.service.load_context()
        ctx = replace(ctx, layers=ctx.layers + (LayerMeta("edit-dwg"),))
        resumed = MakeDwgWindow(self.service, ctx, progress=self.progress)
        self.addCleanup(self._dispose, resumed)
        self.assertEqual(resumed._export_labels(), preview.labels)
        resumed._overrides = (replace(req.overrides[0], title="修改"),)
        self.assertEqual(resumed._export_labels()[0].text, "修改")
        resumed._overrides = (replace(req.overrides[0], side="bottom"),)
        with self.assertRaisesRegex(ValueError, "重新生成"):
            resumed._export_labels()
        resumed._toggle_layer("gbl")
        with patch.object(self.service, "export_dwg") as export:
            resumed._on_export_dwg()
            export.assert_not_called()
