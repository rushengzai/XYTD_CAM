"""只在夹具目录内验证升级时最后一次用户修改、并发冲突与命名预设。"""

import json
import os
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

if __package__:
    from . import test_installer as fixtures
else:
    import test_installer as fixtures

from xytd_cam import app_installer
from xytd_cam.core.step_naming import PRESET_NET_PCS, PRESET_ORIG_EDIT, load_step_naming_config
from xytd_cam.modules import installer
from xytd_cam.ui.apps import installer_window


class UpgradeTests(fixtures.InstallerCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"XYTD_THEME_PREFS_PATH": str(self.root / "prefs.json")}))
        self.enterContext(patch.object(installer, "GENESIS_ROOTS", ()))
        self.enterContext(patch.dict(os.environ, {"GENESIS_DIR": self.genesis.as_posix()}))
        self.original = (fixtures.binding("F3", "keep") + fixtures.binding("F10", "before.csh")).encode()
        self.bindings.write_bytes(self.original)
        self.csh.parent.mkdir()
        self.csh.write_bytes(b"initial external script")
        result = self.service.install(replace(self.request, step_naming_preset=PRESET_NET_PCS))
        self.assertTrue(result.ok, result.message)
        self.request = replace(self.request, password="", step_naming_preset=PRESET_NET_PCS)
        self.config = self.install_dir / installer.INSTALL_CONFIG_NAME
        self.create_payload(b"new files")

    def snapshot(self):
        return {p.relative_to(self.root): (p.read_bytes(), p.stat().st_mtime_ns) if p.is_file() else None
                for p in self.root.rglob("*")}

    def check_refusal(self, label):
        before = self.snapshot()
        with patch.object(installer, "_stop_dock") as stop:
            self.service._kill_running = True
            result = self.service.install(self.request)
            stop.assert_not_called()
        self.assertFalse(result.ok)
        self.assertIn(label, result.message)
        self.assertIn("备份", result.message)
        self.assertIn("停止", result.message)
        self.assertEqual(self.snapshot(), before)

    def test_user_rebound_f10_keeps_both_current_binding_and_initial_backup(self):
        self.bindings.write_bytes(self.original.replace(b"before.csh", b"latest.csh"))
        self.check_refusal("F10")

    def test_user_modified_launcher_stays_intact(self):
        self.csh.write_bytes(self.csh.read_bytes() + b"# latest user change\n")
        self.check_refusal(installer.CSH_FILENAME)

    def test_removed_external_key_is_not_silently_reinstated(self):
        self.bindings.write_bytes(fixtures.binding("F3", "keep").encode())
        self.check_refusal("F10")

    def test_user_changed_both_files_and_added_another_key(self):
        self.csh.write_bytes(b"custom launch command\n")
        self.bindings.write_bytes(self.original.replace(b"before.csh", b"latest.csh")
                                  + fixtures.binding("F7", "user.csh").encode())
        self.check_refusal(installer.CSH_FILENAME)

    def test_legacy_line_endings_and_already_restored_binding_can_upgrade(self):
        self.csh.write_bytes(self.csh.read_bytes().replace(b"\n", b"\r\n"))
        latest = self.original.replace(b"keep", b"updated") + fixtures.binding("F5", "other.csh").encode()
        self.bindings.write_bytes(latest)
        result = self.service.install(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.backup.read_bytes(), self.original)
        self.assertEqual(self.bindings.read_bytes(), latest.replace(b"before.csh", installer.CSH_FILENAME.encode()))
        self.assertTrue(self.service.uninstall(self.request).ok)
        self.assertEqual(self.bindings.read_bytes(), latest)
        self.assertEqual(self.csh.read_bytes(), b"initial external script")

    def test_change_after_read_or_after_launch_update_does_not_lose_other_key(self):
        for stage in (70, 85):
            with self.subTest(stage=stage):
                self.bindings.write_bytes(self.original)
                latest = self.original + fixtures.binding("F7", "concurrent.csh").encode()
                expected = self.snapshot()

                def edit(percent, message):
                    if percent == stage:
                        self.bindings.write_bytes(latest)
                        expected[self.bindings.relative_to(self.root)] = latest, self.bindings.stat().st_mtime_ns

                result = self.service.install(self.request, edit)
                self.assertFalse(result.ok)
                self.assertIn("bindings", result.message)
                self.assertIn("已更改", result.message)
                self.assertEqual(self.snapshot(), expected)

    def test_config_edited_while_staging_does_not_get_overwritten(self):
        latest = self.config.read_bytes().replace(PRESET_NET_PCS.encode(), PRESET_ORIG_EDIT.encode())
        self.assertNotEqual(latest, self.config.read_bytes())

        def edit(percent, message):
            if percent == 70:
                self.config.write_bytes(latest)

        result = self.service.install(self.request, edit)
        self.assertFalse(result.ok)
        self.assertIn(self.config.name, result.message)
        self.assertEqual(self.config.read_bytes(), latest)
        self.assertEqual((self.install_dir / "XYTD_Runner.exe").read_bytes(), b"v1")

    def test_failure_after_publishing_f10_keeps_other_edits_and_restores_original_f10(self):
        self.bindings.write_bytes(self.original)
        before = self.snapshot()
        added = fixtures.binding("F7", "other.csh").encode()
        seen = []

        def edit(percent, message):
            if percent == 95:
                current = self.bindings.read_bytes()
                seen.append(current)
                self.bindings.write_bytes(current.replace(b"keep", b"latest") + added)

        with patch.object(installer, "verify_install_access", side_effect=RuntimeError("access denied")):
            result = self.service.install(self.request, edit)
        self.assertFalse(result.ok)
        self.assertIn("access denied", result.message)
        self.assertEqual(seen, [self.original.replace(b"before.csh", installer.CSH_FILENAME.encode())])
        self.assertEqual(self.bindings.read_bytes(), self.original.replace(b"keep", b"latest") + added)
        after = self.snapshot()
        key = self.bindings.relative_to(self.root)
        before.pop(key)
        after.pop(key)
        self.assertEqual(before, after)

    def test_new_f10_during_rollback_kept_separate_from_original(self):
        self.bindings.write_bytes(self.original)
        external = self.original.replace(b"before.csh", b"external.csh") + fixtures.binding("F7", "extra").encode()

        def edit(percent, message):
            if percent == 95:
                self.bindings.write_bytes(external)
                raise RuntimeError("stop after publish")

        result = self.service.install(self.request, edit)
        self.assertFalse(result.ok)
        self.assertIn("回退未完成", result.message)
        self.assertIn("无法安全合并", result.message)
        self.assertEqual(self.bindings.read_bytes(), self.original)
        saved, = self.root.rglob(".old-live-bindings")
        self.assertIn(str(saved), result.message)
        self.assertEqual(saved.read_bytes(), external)
        self.assertEqual((self.install_dir / "XYTD_Runner.exe").read_bytes(), b"v1")
        self.assertFalse(any(self.root.rglob("*.xytd-install.lock")))

    def test_failed_detach_of_live_binding_never_overwrites_the_edit(self):
        self.bindings.write_bytes(self.original)
        external = self.original.replace(b"before.csh", b"external.csh")
        move = Path.replace

        def locked(path, target):
            if path == self.bindings and target.name == ".old-live-bindings":
                raise PermissionError("locked")
            return move(path, target)

        def edit(percent, message):
            if percent == 95:
                self.bindings.write_bytes(external)
                raise RuntimeError("stop after publish")

        with patch.object(Path, "replace", locked):
            result = self.service.install(self.request, edit)
        self.assertFalse(result.ok)
        self.assertIn("未覆盖现有文件", result.message)
        self.assertEqual(self.bindings.read_bytes(), external)
        saved, = self.root.rglob(".old-bindings")
        self.assertIn(str(saved), result.message)
        self.assertEqual(saved.read_bytes(), self.original)

    def test_silent_upgrade_uses_saved_preset(self):
        with patch.object(app_installer, "InstallerService", return_value=self.service), \
                patch.object(app_installer.sys, "stdout", None):
            code = app_installer.main(["--silent", "--install-dir", str(self.install_dir),
                                       "--genesis-dir", str(self.genesis)])
        self.assertEqual(code, 0)
        self.assertEqual(load_step_naming_config(self.install_dir).primary_name("edit"), "pcs")
        self.assertEqual((self.install_dir / "XYTD_Runner.exe").read_bytes(), b"new files")

    def window(self, target):
        self.enterContext(patch("xytd_cam.ui.widgets.base_dialog.apply_win10_window_chrome"))
        self.enterContext(patch("xytd_cam.ui.widgets.base_dialog.bring_to_front"))
        self.enterContext(patch.object(installer, "default_install_dir", return_value=target.as_posix()))
        self.worker = self.enterContext(patch.object(installer_window, "_InstallWorker"))
        win = installer_window.InstallerWindow(self.service)
        self.addCleanup(win.close)
        self.addCleanup(setattr, win, "_worker", None)
        self.addCleanup(win._set_busy, False, "")
        return win

    def test_select_existing_nondefault_target_loads_actual_preset(self):
        win = self.window(self.root / "empty")
        self.assertEqual(win.preset_segment.currentData(), PRESET_ORIG_EDIT)
        win.install_dir_input.setText(self.install_dir.as_posix())
        self.assertEqual(win.preset_segment.currentData(), PRESET_NET_PCS)
        self.assertIn("冲突", win.hotkey_banner.label.text())
        win.btn_ok.click()
        self.worker.assert_called_once()
        self.assertEqual(self.worker.call_args.args[1].step_naming_preset, PRESET_NET_PCS)

    def test_explicit_preset_change_survives_revalidation(self):
        win = self.window(self.install_dir)
        win.preset_segment.setCurrentData(PRESET_ORIG_EDIT, animate=False)
        win.genesis_dir_input.setText(self.sys_dir.as_posix())
        win.btn_ok.click()
        self.worker.assert_called_once()
        self.assertEqual(self.worker.call_args.args[1].step_naming_preset, PRESET_ORIG_EDIT)

    def test_changed_preset_requires_fresh_confirmation(self):
        win = self.window(self.install_dir)
        self.assertEqual(win.preset_segment.currentData(), PRESET_NET_PCS)
        data = installer.read_install_config(self.install_dir)
        data["step_naming_preset"] = PRESET_ORIG_EDIT
        self.config.write_text(json.dumps(data), encoding="utf-8")
        before = self.snapshot()
        win.btn_ok.click()
        self.worker.assert_not_called()
        self.assertEqual(win.preset_segment.currentData(), PRESET_ORIG_EDIT)
        self.assertIn("重新读取", win.warning_banner.label.text())
        self.assertEqual(self.snapshot(), before)
        win.btn_ok.click()
        self.worker.assert_called_once()
        self.assertEqual(self.worker.call_args.args[1].step_naming_preset, PRESET_ORIG_EDIT)
