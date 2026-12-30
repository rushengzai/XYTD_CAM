from __future__ import annotations

import json
import os
import struct
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path, PureWindowsPath
from unittest.mock import Mock, patch

from xytd_cam import app_installer
from xytd_cam.core.access_code import INSTALL_INTEGRITY_KEY, is_verified_upgrade
from xytd_cam.core.step_naming import PRESET_CUSTOM, PRESET_NET_PCS, PRESET_ORIG_EDIT
from xytd_cam.modules import installer
from xytd_cam.modules.installer import (
    BACKUP_FILENAME, CSH_FILENAME, INSTALL_CONFIG_NAME, SCR_START_FILENAME, InstallerService,
    build_dock_csh_content, detect_genesis_dirs, find_bound_script, find_scr_start,
    normalize_genesis_dir, patch_bindings_text, remove_binding_text,
)
from xytd_cam.contracts import InstallRequest, InstallResult
from xytd_cam.ui.theme.tokens import APP_VERSION
from tests.temp_paths import temp_dir

_TEAM_CODE = "XYTD" + "135791"


def _write_minimal_pe(path: Path, size: int = 4096) -> None:
    data = bytearray(size)
    data[0:2] = b"MZ"
    pe_offset = 0x80
    struct.pack_into("<I", data, 0x3C, pe_offset)
    data[pe_offset:pe_offset + 4] = b"PE\x00\x00"
    path.write_bytes(bytes(data))


def binding(key, script):
    return f"   BINDING {{\n       KEY={key}\n       SCRIPT={script}\n   }}\n"


class BindingTests(unittest.TestCase):
    def test_appends_f10_to_existing_keys_and_empty_text(self):
        other = "# Keep\n" + "".join(binding(f"F{key}", f"script{key}") for key in (2, 3, 4, 9, 6))
        for text in ("", other, other.rstrip("\n")):
            with self.subTest(text=text):
                patched = patch_bindings_text(text)
                self.assertTrue(patched.startswith(text))
                self.assertEqual(patched.count("KEY=F10"), 1)
                self.assertEqual(find_bound_script(patched), CSH_FILENAME)
                self.assertEqual(patch_bindings_text(patched), patched)

    def test_edits_only_f10_script_in_crlf_text_with_comments(self):
        original = ("# BINDING { KEY=F10 SCRIPT=ignore.csh }\n" + binding("F9", "keep")
                    + "BINDING {\n    KEY = f10\n    SCRIPT = old_script.csh  # keep comment\n}\n")
        original = original.replace("\n", "\r\n")
        self.assertEqual(find_bound_script(original), "old_script.csh")
        self.assertEqual(patch_bindings_text(original), original.replace("old_script.csh", CSH_FILENAME))

    def test_fills_missing_script_and_removes_only_managed_binding(self):
        missing = "BINDING {\r\n    KEY=F10\r\n}\r\n"
        patched = patch_bindings_text(missing)
        self.assertEqual(patched, missing.replace("}\r\n", f"       SCRIPT={CSH_FILENAME}\r\n}}\r\n"))
        keep = binding("F2", CSH_FILENAME) + binding("F10", "new.csh")
        self.assertEqual(remove_binding_text(keep + patched), keep)
        self.assertEqual(find_bound_script("BINDING {KEY=F10 SCRIPT=inline.csh}\n"), "inline.csh")

    def test_launcher_uses_posix_paths_and_lf(self):
        script = build_dock_csh_content(PureWindowsPath("D:/XYTD_CAM"))
        self.assertEqual(script.encode("ascii"), b"#!/bin/csh -f\nD:/XYTD_CAM/XYTD_Dock.exe >&! /dev/null &\nexit\n")
        self.assertIn("'D:/CAM(1)/XYTD_Dock.exe'", build_dock_csh_content(PureWindowsPath("D:/CAM(1)")))


class DefaultInstallDirTests(unittest.TestCase):
    def test_prefers_only_an_available_fixed_d_drive(self):
        for kind, ready, expected in (
            (5, True, "E:"),  # 已挂载安装光盘，根目录存在。
            (4, True, "E:"), (2, True, "E:"), (1, False, "E:"), (0, False, "E:"),
            (3, False, "E:"), (3, True, "D:"),
        ):
            with self.subTest(kind=kind, ready=ready), patch.dict(os.environ, {"SystemDrive": "E:"}), \
                    patch("ctypes.WinDLL") as dll, patch.object(installer, "Path") as path:
                drive_type = dll.return_value.GetDriveTypeW
                drive_type.return_value = kind
                path.return_value.exists.return_value = path.return_value.is_dir.return_value = ready
                self.assertEqual(installer.default_install_dir(), expected + "/XYTD_CAM")
                drive_type.assert_called_once_with("D:\\")
                if kind != 3:
                    path.assert_not_called()

    def test_drive_query_failure_with_invalid_system_drive_uses_c(self):
        with patch.dict(os.environ, {"SystemDrive": "bad/path"}), \
                patch("ctypes.WinDLL", side_effect=OSError("unavailable")), patch.object(installer, "Path"):
            self.assertEqual(installer.default_install_dir(), "C:/XYTD_CAM")


class InstallerCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(temp_dir(prefix="tmp_install_")))
        self.genesis = self.root / "genesis"
        self.sys_dir = self.genesis / "sys"
        self.sys_dir.mkdir(parents=True)
        self.install_dir = self.root / "XYTD_CAM"
        self.bindings = self.sys_dir / "bindings"
        self.backup = self.sys_dir / BACKUP_FILENAME
        self.csh = self.sys_dir / "scripts" / CSH_FILENAME
        self.payload = self.root / "suite.zip"
        self.request = InstallRequest(self.install_dir.as_posix(), self.genesis.as_posix(), password=_TEAM_CODE)
        self.service = InstallerService(self.payload, search_roots=(self.genesis,), kill_running=False)
        self.create_payload()

    def create_payload(self, version=b"v1", extra=None):
        with zipfile.ZipFile(self.payload, "w") as bundle:
            for name in ("XYTD_Dock.exe", "XYTD_Runner.exe", "_internal/PyQt5/test.dll"):
                bundle.writestr(name, version)
            if extra is not None:
                bundle.writestr(extra, b"extra")


class InstallerTests(InstallerCase):
    def test_frozen_preview_reports_missing_child_without_stderr(self):
        with (
            patch.object(app_installer.sys, "frozen", True, create=True),
            patch.object(app_installer.sys, "stderr", None),
            patch.object(app_installer, "_prepare_gui_runtime", return_value=None),
            patch("xytd_cam.ui.widgets.window_utils.show_error_dialog") as report,
            patch.dict(app_installer.sys.modules, {"xytd_cam.ui.previews.preview_exports": None}),
        ):
            app_installer.sys.modules.pop("xytd_cam.ui.previews.preview", None)
            self.assertEqual(app_installer.main(["--preview"]), 1)
        report.assert_called_once_with("离线预览不可用", "当前生产版本不包含离线预览模块，请在源码环境运行预览。")

    def test_gui_reuses_suite_bindings_and_assets_without_extracting_runner(self):
        (self.root / "payload").mkdir()
        bundle = self.root / "payload/XYTD_CAM_Suite.zip"
        files = ("PyQt5/QtCore.pyd", "PyQt5/Qt5/bin/Qt5Core.dll", "assets/xytd_logo.png")
        with zipfile.ZipFile(bundle, "w") as archive:
            for name in files:
                archive.writestr("_internal/" + name, b"shared")
            archive.writestr("_internal/python38.dll", b"runtime")
            archive.writestr("XYTD_Runner.exe", b"runner")
        with patch.object(app_installer.sys, "_MEIPASS", str(self.root), create=True), \
                patch.object(os, "add_dll_directory", create=True):
            app_installer._prepare_gui_runtime()
            (self.root / files[0]).write_bytes(b"existing")
            app_installer._prepare_gui_runtime()
        self.assertEqual((self.root / files[0]).read_bytes(), b"existing")
        for name in files[1:]:
            self.assertEqual((self.root / name).read_bytes(), b"shared")
        self.assertFalse((self.root / "python38.dll").exists())
        self.assertFalse((self.root / "XYTD_Runner.exe").exists())

    def test_gui_rejects_asset_path_outside_payload_directory(self):
        (self.root / "payload").mkdir()
        with zipfile.ZipFile(self.root / "payload/XYTD_CAM_Suite.zip", "w") as archive:
            archive.writestr("_internal/assets/../extra.dll", b"invalid")
        with patch.object(app_installer.sys, "_MEIPASS", str(self.root), create=True):
            with self.assertRaises(ValueError):
                app_installer._prepare_gui_runtime()
        self.assertFalse((self.root / "extra.dll").exists())

    def test_normalization_discovery_context_and_inspection(self):
        (self.genesis / "e105").mkdir()
        (self.genesis / "e206").mkdir()
        self.bindings.write_text(binding("F10", "existing.csh"), encoding="ascii")
        for path in (self.genesis, self.sys_dir, self.genesis / "e105", self.genesis / "e206"):
            self.assertEqual(normalize_genesis_dir(f" {path} "), self.genesis)
        self.assertIsNone(normalize_genesis_dir(str(self.root / "invalid")))
        self.assertFalse(self.service.inspect_genesis_dir(str(self.root))[0])
        self.assertTrue(self.service.inspect_genesis_dir(str(self.sys_dir))[0])
        with patch.dict(os.environ, {"GENESIS_DIR": str(self.genesis / "e105")}, clear=True), \
                patch.object(installer, "GENESIS_ROOTS", (self.genesis,)), \
                patch.object(installer, "default_install_dir", return_value=self.install_dir.as_posix()):
            self.assertEqual(detect_genesis_dirs((self.sys_dir,)), (self.genesis.as_posix(),))
            context = self.service.load_context()
        self.assertEqual(context.detected_genesis_dir, self.genesis.as_posix())
        self.assertEqual(context.existing_f10_script, "existing.csh")
        self.assertFalse(context.already_installed)
        self.assertEqual(context.step_naming_preset, PRESET_ORIG_EDIT)

    def test_install_persists_and_reads_back_step_naming_preset(self):
        with patch.object(installer, "default_install_dir", return_value=self.install_dir.as_posix()), \
                patch.object(installer, "GENESIS_ROOTS", (self.genesis,)):
            for preset, expected in ((PRESET_NET_PCS, PRESET_NET_PCS), (PRESET_CUSTOM, PRESET_ORIG_EDIT)):
                with self.subTest(preset=preset):
                    result = self.service.install(replace(self.request, step_naming_preset=preset))
                    self.assertTrue(result.ok, result.message)
                    config = installer.read_install_config(self.install_dir)
                    self.assertEqual(config["step_naming_preset"], expected)
                    context = self.service.load_context()
                    self.assertTrue(context.already_installed)
                    self.assertEqual(context.step_naming_preset, expected)

    def test_install_upgrade_and_uninstall_restore_original_bytes(self):
        original = b"\xef\xbb\xbf#\xe5\xae\x9a\xe5\x88\xb6\r\n" + (
            binding("F2", "keep") + binding("F10", "old.csh") + binding("F9", "stay")
        ).replace("\n", "\r\n").encode("ascii")
        self.bindings.write_bytes(original)
        progress = Mock()
        result = self.service.install(self.request, progress)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(progress.call_args.args[0], 100)
        self.assertEqual(self.bindings.read_bytes(), original.replace(b"old.csh", CSH_FILENAME.encode("ascii")))
        self.assertEqual(self.backup.read_bytes(), original)
        self.assertEqual((self.install_dir / "XYTD_Dock.exe").read_bytes(), b"v1")
        self.assertEqual((self.install_dir / "_internal/PyQt5/test.dll").read_bytes(), b"v1")
        self.assertEqual(self.csh.read_bytes(), build_dock_csh_content(self.install_dir).encode("ascii"))
        config = json.loads((self.install_dir / INSTALL_CONFIG_NAME).read_text(encoding="utf-8"))
        self.assertEqual((config["genesis_dir"], config["version"], config["hotkey"]),
                         (self.genesis.as_posix(), APP_VERSION, "F10"))
        self.assertTrue(config.get(INSTALL_INTEGRITY_KEY))
        self.create_payload(b"v2")
        # 有效升级免口令
        updated = self.service.install(replace(self.request, password=""))
        self.assertTrue(updated.ok, updated.message)
        self.assertEqual(self.backup.read_bytes(), original)
        self.assertEqual((self.install_dir / "XYTD_Runner.exe").read_bytes(), b"v2")
        removed = self.service.uninstall(self.request)
        self.assertTrue(removed.ok, removed.message)
        self.assertEqual(self.bindings.read_bytes(), original)
        for path in (self.install_dir, self.csh, self.backup):
            self.assertFalse(path.exists(), path)

    def test_second_install_dir_cannot_take_over_current_launcher(self):
        self.bindings.write_bytes(binding("F10", "old.csh").encode("ascii"))
        self.assertTrue(self.service.install(self.request).ok)
        files = self.csh, self.bindings, self.backup
        original = [p.read_bytes() for p in files]
        other = self.root / "CAM(2)"
        result = self.service.install(InstallRequest(other.as_posix(), self.genesis.as_posix(), password=_TEAM_CODE))
        self.assertFalse(result.ok)
        self.assertIn("卸载", result.message)
        self.assertFalse(other.exists())
        self.assertEqual([p.read_bytes() for p in files], original)

    def test_uninstall_old_copy_keeps_live_binding_and_both_backups(self):
        self.bindings.write_bytes(binding("F10", "old.csh").encode("ascii"))
        self.csh.parent.mkdir()
        self.csh.write_bytes(b"original launcher")
        self.assertTrue(self.service.install(self.request).ok)
        current = self.root / "CAM(2)"
        self.csh.write_bytes(build_dock_csh_content(current).encode("ascii"))
        files = [p for p in self.sys_dir.rglob("*") if p.is_file()]
        original = [p.read_bytes() for p in files]
        result = self.service.uninstall(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertFalse(self.install_dir.exists())
        self.assertEqual([p.read_bytes() for p in files], original)

    def test_legacy_dual_install_without_prior_hotkey_leaves_no_dangling_f10(self):
        for current_first in (True, False):
            for prior_csh in (None, b"pre-existing script"):
                with self.subTest(current_first=current_first, prior_csh=prior_csh):
                    self.csh.parent.mkdir(exist_ok=True)
                    if prior_csh:
                        self.csh.write_bytes(prior_csh)
                    self.assertTrue(self.service.install(self.request).ok)
                    other = InstallRequest((self.root / "CAM2").as_posix(), self.genesis.as_posix(), password=_TEAM_CODE)
                    # 旧版第二次安装把已生成的 F10 当成备份。
                    with patch.object(installer, "_launcher_directory", return_value=None):
                        self.assertTrue(self.service.install(other).ok)
                    pair = (other, self.request) if current_first else (self.request, other)
                    for request in pair:
                        result = self.service.uninstall(request)
                        self.assertTrue(result.ok, result.message)
                        if request == other and prior_csh:
                            self.assertIn("核对 F10", result.message)
                    if prior_csh:
                        self.assertEqual(self.bindings.read_bytes(), patch_bindings_text("").encode("ascii"))
                    else:
                        self.assertFalse(self.bindings.exists())
                    self.assertFalse(self.backup.exists())
                    self.assertEqual(self.csh.read_bytes() if self.csh.exists() else None, prior_csh)
                    if prior_csh:
                        self.bindings.unlink()
                        self.csh.unlink()

    def test_install_and_upgrade_without_original_bindings(self):
        for _ in range(2):
            result = self.service.install(self.request)
            self.assertTrue(result.ok, result.message)
            self.assertFalse(self.backup.exists())
            self.assertEqual(find_bound_script(self.bindings.read_text(encoding="ascii")), CSH_FILENAME)
        result = self.service.uninstall(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertFalse(self.bindings.exists())

    def test_uninstall_without_backup_preserves_other_keys_and_foreign_files(self):
        keep = binding("F2", "keep")
        self.bindings.write_text(keep + binding("F10", CSH_FILENAME), encoding="ascii")
        self.install_dir.mkdir()
        (self.install_dir / "XYTD_Dock.exe").touch()
        other = self.install_dir / "notes.txt"
        other.write_bytes(b"keep me")
        self.assertTrue(self.service.uninstall(self.request).ok)
        self.assertEqual(self.bindings.read_text(encoding="ascii"), keep)
        self.assertEqual(other.read_bytes(), b"keep me")
        self.assertFalse((self.install_dir / "XYTD_Dock.exe").exists())

    def test_uninstall_preserves_later_bindings_and_restores_prior_launcher(self):
        self.csh.parent.mkdir()
        initial_script = b"#!/bin/csh -f\nother_launcher\n"
        self.csh.write_bytes(initial_script)
        original = binding("F10", CSH_FILENAME)
        self.bindings.write_bytes(original.encode("ascii"))
        result = self.service.install(self.request)
        self.assertTrue(result.ok, result.message)
        custom = binding("F10", "updated_by_user.csh") + binding("F5", "added")
        self.bindings.write_bytes(custom.encode("ascii"))
        result = self.service.uninstall(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.bindings.read_bytes(), custom.encode("ascii"))
        self.assertEqual(self.csh.read_bytes(), initial_script)

    def test_rejects_invalid_install_paths_and_unmarked_directory(self):
        invalid = (self.root / "含中文", self.root / "has space", self.genesis,
                   self.genesis / "e105", self.root, self.root / "bad$name")
        for path in invalid:
            with self.subTest(path=path):
                req = InstallRequest(str(path), str(self.genesis))
                self.assertFalse(self.service.install(req).ok)
        self.install_dir.mkdir()
        (self.install_dir / "untouched.txt").touch()
        original = binding("F10", "custom.csh").encode("ascii")
        self.bindings.write_bytes(original)
        self.assertFalse(self.service.uninstall(self.request).ok)
        self.assertEqual(self.bindings.read_bytes(), original)
        self.assertTrue((self.install_dir / "untouched.txt").is_file())

    def test_rejects_unsafe_zip_paths_before_changing_install_or_genesis(self):
        for name in ("../escape", "_internal/../../escape", "C:/escape", "_internal\\..\\escape",
                     "_internal/test.dll:stream", "_internal/NUL.txt", "_internal/./extra"):
            with self.subTest(name=name):
                self.create_payload(extra=name)
                result = self.service.install(self.request)
                self.assertFalse(result.ok)
                self.assertIn("不安全", result.message)
                self.assertFalse(self.install_dir.exists())
                self.assertFalse(self.bindings.exists())

    def test_failed_upgrade_rolls_back_suite_binding_and_launcher(self):
        original = binding("F10", "old.csh").encode("ascii")
        self.bindings.write_bytes(original)
        self.assertTrue(self.service.install(self.request).ok)
        before = [path.read_bytes() for path in (self.bindings, self.backup, self.csh)]
        self.create_payload(b"v2")
        replace = installer._replace

        def fail_on_launcher(target, *args):
            if target == self.csh:
                raise PermissionError("locked")
            return replace(target, *args)

        with patch.object(installer, "_replace", side_effect=fail_on_launcher):
            result = self.service.install(self.request)
        self.assertFalse(result.ok)
        self.assertIn("以管理员身份运行", result.message)
        self.assertEqual([path.read_bytes() for path in (self.bindings, self.backup, self.csh)], before)
        self.assertEqual((self.install_dir / "XYTD_Runner.exe").read_bytes(), b"v1")

    def test_silent_entry_returns_result_without_loading_gui(self):
        args = ["--silent", "--install-dir", str(self.install_dir), "--genesis-dir", str(self.genesis)]
        with patch.object(app_installer, "InstallerService") as service, \
                patch.object(app_installer, "_prepare_gui_runtime") as gui, \
                patch.object(app_installer.sys, "stdout", None), patch.object(app_installer.sys, "stderr", None):
            service.return_value.install.return_value = InstallResult(True)
            service.return_value.uninstall.return_value = InstallResult(False)
            self.assertEqual(app_installer.main(args), 0)
            self.assertEqual(app_installer.main(args + ["--uninstall"]), 1)
            service.return_value.install.assert_called_once()
            service.return_value.uninstall.assert_called_once()
            gui.assert_not_called()

    def test_first_install_requires_valid_password_and_blocks_fake_upgrade_bypass(self):
        for bad in ("", "wrong_pass"):
            with self.subTest(bad=bad):
                res = self.service.install(replace(self.request, password=bad))
                self.assertFalse(res.ok)
                self.assertIn("口令", res.message)
                self.assertFalse(self.install_dir.exists())

        # 0 字节假 XYTD_Dock.exe + 伪造 JSON 不得绕过口令
        self.install_dir.mkdir()
        (self.install_dir / "XYTD_Dock.exe").write_bytes(b"")
        (self.install_dir / "_internal").mkdir()
        (self.install_dir / INSTALL_CONFIG_NAME).write_text(
            json.dumps({"version": "V2.8", "genesis_dir": self.genesis.as_posix()}), encoding="utf-8",
        )
        res_zero = self.service.install(replace(self.request, password=""))
        self.assertFalse(res_zero.ok)
        self.assertIn("口令", res_zero.message)

        # 伪造 install_integrity 也不得绕过
        _write_minimal_pe(self.install_dir / "XYTD_Dock.exe")
        (self.install_dir / INSTALL_CONFIG_NAME).write_text(
            json.dumps({
                "version": "V2.8",
                "genesis_dir": self.genesis.as_posix(),
                INSTALL_INTEGRITY_KEY: "forged-sig",
            }),
            encoding="utf-8",
        )
        res_forged = self.service.install(replace(self.request, password=""))
        self.assertFalse(res_forged.ok)
        self.assertIn("口令", res_forged.message)

        # 合法旧版安装（无 install_integrity，但有有效 PE + _internal + 合法 JSON）免口令升级
        (self.install_dir / INSTALL_CONFIG_NAME).write_text(
            json.dumps({"version": "V2.8", "genesis_dir": self.genesis.as_posix()}), encoding="utf-8",
        )
        self.assertTrue(is_verified_upgrade(self.install_dir))
        res_legacy = self.service.install(replace(self.request, password=""))
        self.assertTrue(res_legacy.ok, res_legacy.message)

    def test_scr_start_check_warns_when_missing_and_clears_when_present(self):
        res_missing = self.service.install(self.request)
        self.assertTrue(res_missing.ok, res_missing.message)
        self.assertIn(SCR_START_FILENAME, res_missing.warning)
        self.assertIn("10004", res_missing.warning)

        scr_file = self.genesis / "e105" / "all" / SCR_START_FILENAME
        scr_file.parent.mkdir(parents=True)
        scr_file.write_text("#!/bin/csh\n", encoding="ascii")
        self.assertEqual(find_scr_start(self.genesis), scr_file)
        res_ok = self.service.install(replace(self.request, password=""))
        self.assertTrue(res_ok.ok, res_ok.message)
        self.assertEqual(res_ok.warning, "")

        # GENESIS_EDIR 优先定位
        alt = self.genesis / "e109" / "all" / SCR_START_FILENAME
        alt.parent.mkdir(parents=True)
        alt.write_text("#!/bin/csh\n", encoding="ascii")
        with patch.dict(os.environ, {"GENESIS_EDIR": "e109"}):
            self.assertEqual(find_scr_start(self.genesis), alt)


class InstallerWindowUiTests(unittest.TestCase):
    def test_header_elided_status_and_inline_confirm_bar(self):
        from xytd_cam.ui.widgets.dialog_layout import _ElidedStatusLabel, _HeaderCard
        from xytd_cam.ui.widgets.dialog_prompts import InlineConfirmBar
        from xytd_cam.ui.apps.installer_window import InstallerWindow
        from xytd_cam.ui.theme.liquid_theme import get_theme_manager
        from xytd_cam.ui.previews.preview import _PreviewInstallerService
        from xytd_cam.ui.theme.tokens import THEME_DARK, THEME_LIGHT

        win = InstallerWindow(_PreviewInstallerService())
        self.addCleanup(win.close)
        self.assertIsInstance(win._header_card, _HeaderCard)
        self.assertIsInstance(win.status_label, _ElidedStatusLabel)
        self.assertIsInstance(win.confirm_bar, InlineConfirmBar)
        self.assertIs(win.uninstall_confirm_card, win.confirm_bar)
        self.assertTrue(win.confirm_bar.isHidden())
        win.show()
        win._on_uninstall()
        self.assertFalse(win.confirm_bar.isHidden())
        self.assertIn("卸载", win.confirm_bar.badge.text())
        self.assertIn("bindings", win.confirm_bar.label.text())
        # Esc 分层退避优先关闭内联确认条而不关闭窗体
        win._handle_escape(win._on_cancel)
        self.assertTrue(win.confirm_bar.isHidden())
        self.assertTrue(win.isVisible())
        mgr = get_theme_manager()
        self.addCleanup(mgr.apply_theme, mgr.current_theme, persist=False)
        for theme in (THEME_DARK, THEME_LIGHT):
            mgr.apply_theme(theme, persist=False)
            self.assertFalse(win.grab().isNull())
