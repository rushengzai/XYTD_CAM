"""Batch 3 离线验收。只验证模板、纯函数和模拟的文件访问，不连接 Hyper-V。"""

import ctypes
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import MagicMock, Mock, call, patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/vm"))
import vm_e2e_batch3 as guest
import vm_e2e_batch3_host as host


class GuestTests(unittest.TestCase):
    def test_portable_python_import_without_qt(self):
        code = (
            "import sys; sys.path.insert(0, 'scripts/vm'); import vm_e2e_batch3; "
            "assert not any(m.startswith('PyQt5') for m in sys.modules)"
        )
        subprocess.run([sys.executable, "-I", "-S", "-B", "-c", code], cwd=ROOT, check=True, capture_output=True)

    def test_only_standard_user_in_console_session(self):
        guest.check_identity("S01Lab", 0, 1)
        for args in (("S01Lab", 1, 1), ("S01Lab", 0, 0), ("S01Lab", 0, 2), ("Other", 0, 1)):
            with self.subTest(args=args), self.assertRaises(AssertionError):
                guest.check_identity(*args)

    def test_native_dpi_and_work_area_including_negative_origin(self):
        work = (-1920, 20, 0, 1040)
        for dpi in (96, 120, 144, 192):
            with self.subTest(dpi=dpi):
                guest.check_bounds(work, work, dpi, dpi)
                guest.check_bounds((-1800, 21, -20, 1000), work, dpi, dpi)
                with self.assertRaises(AssertionError):
                    guest.check_bounds(work, work, dpi + 1, dpi)
        for index, delta in enumerate((-1, -1, 1, 1)):
            outside = list(work)
            outside[index] += delta
            with self.subTest(edge=index), self.assertRaises(AssertionError):
                guest.check_bounds(tuple(outside), work, 192, 192)

    def setUp(self):
        self.paths = [Path("C:/XYTD_CAM") / name for name in (
            "XYTD_Dock.exe", "XYTD_Runner.EXE", "_internal/x.dll", "_internal/mod.PYD", "install_config.json"
        )]
        self.expected = {str(p): hashlib.sha256(p.name.encode()).hexdigest() for p in self.paths}

    def test_all_files_readable_and_binary_execute_permission(self):
        probe = Mock()
        with patch.object(guest, "sha256", side_effect=lambda p: self.expected[str(p)]):
            actual = guest.check_access(self.paths, self.expected.copy(), probe)
        self.assertEqual(actual, self.expected)
        self.assertCountEqual(probe.call_args_list, [call(p, p != self.paths[-1]) for p in self.paths])

    def test_access_denied_is_fatal_even_when_bytes_match(self):
        def deny_module(path, executable):
            if path == self.paths[-2] and executable:
                raise PermissionError(5, "Access is denied")

        with patch.object(guest, "sha256", side_effect=lambda p: self.expected[str(p)]):
            with self.assertRaises(PermissionError):
                guest.check_access(self.paths, self.expected, deny_module)

    def test_manifest_must_match_exactly(self):
        changed = {**self.expected, str(self.paths[0]): "0" * 64}
        extra = {**self.expected, "missing.exe": "a" * 64}
        missing = dict(list(self.expected.items())[1:])
        with patch.object(guest, "sha256", side_effect=lambda p: self.expected[str(p)]):
            for manifest in (changed, extra, missing, {}):
                with self.subTest(manifest=manifest), self.assertRaises(AssertionError):
                    guest.check_access(self.paths, manifest, Mock())


class NativeUiTests(unittest.TestCase):
    def test_measure_prefers_visible_frame_but_retains_shadow_and_rejects_real_overflow(self):
        work, shadow = (0, 0, 1024, 718), (32, 43, 994, 721)
        visible = (39, 43, 987, 714)

        def fill(rect, coords):
            rect.left, rect.top, rect.right, rect.bottom = coords
            return True

        for rect, frame, valid in ((shadow, visible, True), (visible, shadow, False),
                                   (visible, None, True), (shadow, None, False)):
            report = {}

            def dwm(hwnd, attribute, target, size):
                self.assertEqual((attribute, size), (9, ctypes.sizeof(guest.W.RECT)))
                if frame is None:
                    return -1
                fill(target, frame)
                return 0

            functions = {
                "GetMonitorInfoW": lambda monitor, info: fill(info.work, work),
                "GetWindowRect": lambda hwnd, target: fill(target, rect),
                "DwmGetWindowAttribute": dwm,
                "GetDpiForWindow": lambda hwnd: 120,
            }
            with self.subTest(rect=rect, frame=frame), patch.object(
                guest, "api", side_effect=lambda name, *args, **kw: functions.get(name, Mock())
            ):
                if valid:
                    self.assertEqual(guest.measure(15, 125, report), frame or rect)
                else:
                    with self.assertRaises(AssertionError):
                        guest.measure(15, 125, report)
                entry, = report["windows"]
                self.assertEqual((entry["rect"], entry["frame"], entry["work"]), (rect, frame, work))

    def test_temporary_display_mode_is_enumerated_then_read_back(self):
        mode_type = guest.DEVMODEW
        self.assertEqual(ctypes.sizeof(mode_type), 220)
        self.assertEqual((mode_type.dmPelsWidth.offset, mode_type.dmPelsHeight.offset), (172, 176))
        original, requested = (1024, 768), (1920, 1080)
        for supported, rc in ((True, 0), (True, -2), (False, None)):
            modes = [original, (1920, 1200)] + ([requested] if supported else [])
            report, events = {}, []

            def enum(device, index, mode):
                self.assertIsNone(device)
                self.assertEqual(mode.dmSize, ctypes.sizeof(mode_type))
                if index in (-1, 0xffffffff):
                    size = requested if "change" in events and rc == 0 else original
                    events.append("read")
                elif index < len(modes):
                    size = modes[index]
                else:
                    return False
                mode.dmPelsWidth, mode.dmPelsHeight = size
                return True

            def change(mode, flags):
                self.assertEqual((mode.dmPelsWidth, mode.dmPelsHeight), requested)
                self.assertEqual(mode.dmFields, 0x00180000)
                self.assertEqual(flags, 0)
                events.append("change")
                return rc

            functions = {"EnumDisplaySettingsW": enum, "ChangeDisplaySettingsW": change}
            with self.subTest(supported=supported, rc=rc), patch.object(
                guest, "api", side_effect=lambda name, *args: functions[name]
            ), patch.object(guest.time, "sleep", side_effect=lambda delay: events.append(delay)):
                guest.configure_display(report)
                self.assertEqual(events.count("change"), int(supported))
                self.assertEqual(events[-1], "read")
                if rc == 0:
                    self.assertEqual(events[-3:], ["change", 0.8, "read"])
                self.assertEqual(report["screen_size"], list(requested if rc == 0 else original))
                self.assertEqual(report["display_change_rc"], rc)

    def test_125_skeleton_captured_in_guest_evidence_directory(self):
        skeleton, evidence = Mock(), {}
        skeleton.winId.return_value = 51
        with patch.dict(guest.os.environ, XYTD_OUT_DIR="screens"), patch.object(guest, "capture") as capture:
            guest.capture_skeleton(skeleton, evidence)
            capture.assert_called_once_with(Path("screens"), evidence, "dpi125_skeleton", 125, 51)
            skeleton.close.assert_called_once_with()
        output = b'dpi125_skeleton.png\r\n{"windows":[{}]}\r\n'
        with patch.object(guest.subprocess, "check_output", return_value=output):
            self.assertEqual(guest.internal_check(None, {}), {"windows": [{}]})

    def test_f10_focus_x64_layout_scancode_down_up(self):
        self.assertEqual(ctypes.sizeof(guest.Input), 40)
        self.assertEqual([getattr(guest.Input, name).offset for name in ("kind", "vk", "scan", "flags")],
                         [0, 8, 10, 12])
        send_input = Mock(return_value=2)
        windows = [(51, 10, "GenFlex E105 pid:10"), (52, 10, "edit")]
        with patch.object(guest, "windows", return_value=windows), patch.object(guest, "focus") as focus, \
                patch.object(guest, "api", return_value=send_input) as api, patch.object(guest.time, "sleep"):
            guest.f10()
            focus.assert_called_once_with(51)
            api.assert_called_once_with("SendInput", guest.W.UINT, guest.W.UINT, ctypes.POINTER(guest.Input), ctypes.c_int)
            count, events, size = send_input.call_args.args
            self.assertEqual((count, size), (2, 40))
            self.assertEqual([(e.kind, e.vk, e.scan, e.flags) for e in events],
                             [(1, 0x79, 0x44, 8), (1, 0x79, 0x44, 10)])
            send_input.return_value = 1
            with self.assertRaises(AssertionError):
                guest.f10()

    def test_native_scale_theme_matrix_and_installer(self):
        out, report = Path("screens"), {}
        with patch.object(guest, "configure_display") as configure, patch.object(guest, "preview") as preview, \
                patch.object(guest, "installer_preview") as setup:
            for scale in (125, 150, 200):
                guest.dpi_check(out, report, scale)
            self.assertEqual(configure.call_args_list, [call(report)] * 3)
            self.assertEqual(preview.call_args_list, [
                call(out, report, 125, ("light", "copper", "warm"), "dpi125_light_copper_warm"),
                call(out, report, 150, ("dark", "amethyst", "oled"), "dpi150_dark_amethyst_oled"),
                call(out, report, 200, ("light", "graphite", "neutral"), "dpi200_light_graphite_neutral"),
                call(out, report, 200, ("dark", "pine", "tinted"), "dpi200_dark_pine_tinted"),
            ])
            setup.assert_called_once_with(out, report, 200)

    def test_each_preview_isolated_from_qt_scaling_overrides_and_personal_preferences(self):
        overrides = dict(QT_SCALE_FACTOR="2", QT_SCREEN_SCALE_FACTORS="2", QT_FONT_DPI="192", QT_DEVICE_PIXEL_RATIO="2")
        with patch.object(guest.os, "environ", {**overrides, "XYTD_THEME_PREFS_PATH": "personal"}), \
                patch.object(guest.h, "write_json") as write:
            paths = []
            for label in ("first", "second"):
                env = guest.preview_env(Path("screens"), label, "light", "copper", "warm")
                self.assertTrue(overrides.keys().isdisjoint(env))
                prefs = Path(env["XYTD_THEME_PREFS_PATH"])
                self.assertEqual(prefs.parent, Path("screens"))
                paths.append(prefs)
                write.assert_called_with(prefs, dict(theme="light", theme_preset="copper", theme_surface="warm"))
            self.assertNotEqual(*paths)

    def test_125_percent_ball_must_clear_tool(self):
        with patch.object(guest, "open_tool", return_value=12), patch.object(guest, "collapse", return_value=13), \
                patch.object(guest, "capture", return_value=[(0, 0, 100, 100), (99, 10, 110, 20)]), \
                patch.object(guest, "click"), patch.object(guest, "window"), patch.object(guest, "close_window"):
            with self.assertRaises(AssertionError):
                guest.preview_tool(Path("screens"), {}, 125, 10, 2)


class GenesisTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.folder = MagicMock()
        self.owner = self.folder.__truediv__.return_value
        self.owner.read_text.return_value = "17@vm"

    def dispatch(self, op, job=guest.TWO):
        return guest.dispatch(self.client, self.folder, op, job, "", "17@vm", {}, {})

    def test_open_does_not_checkout_until_requested(self):
        with patch("xytd_cam.core.genesis_session.runner_jobs", side_effect=[[], [guest.TWO]]):
            self.dispatch("open")
        self.client.checked_com.assert_called_once_with("open_job", job=guest.TWO)
        self.dispatch("checkout")
        self.client.checked_com.assert_called_with("check_inout", mode="out", type="job", job=guest.TWO)

    def test_cleanup_checks_in_before_closing_and_rechecks_open_jobs(self):
        self.client.checked_com.return_value = "yes"
        with patch("xytd_cam.core.genesis_session.runner_jobs", side_effect=[[guest.TWO], []]) as jobs:
            self.dispatch("close")
        self.assertEqual(jobs.call_count, 2)
        self.assertEqual(self.client.checked_com.call_args_list, [
            call("check_inout", mode="test", type="job", job=guest.TWO),
            call("check_inout", mode="in", type="job", job=guest.TWO),
            call("close_job", job=guest.TWO),
        ])

    def test_other_jobs_and_session_markers_are_rejected_before_writing(self):
        self.owner.read_text.return_value = "18@vm"
        for job in ("production", guest.TWO, guest.FOUR):
            for op in ("delete", "checkout", "close"):
                with self.subTest(job=job, op=op), self.assertRaises(AssertionError):
                    self.dispatch(op, job)
        self.client.checked_com.assert_not_called()

    def test_batch2_busy_misdiagnosis_and_incomplete_failures_stop_before_checkout(self):
        for message in ("Genesis 当前忙或存在未关闭弹窗", "保存工单失败：其他错误", "112070",
                        "保存工单失败：112070，Genesis 当前忙或存在未关闭弹窗"):
            vm = MagicMock()
            vm.out.__truediv__.return_value.as_posix.return_value = "exports"
            service = vm.service.return_value
            service.run.return_value = Mock(ok=False, message=message)
            with self.subTest(message=message), self.assertRaises(AssertionError):
                guest.verify_tgz(vm, {})
            vm.fixture.assert_not_called()
            self.assertIs(service.run.call_args.args[0].save_before_export, True)


class AdminTests(unittest.TestCase):
    def test_report_requires_each_lifecycle_step_and_original_bindings(self):
        checks = (
            "ok", "empty_rejected", "wrong_rejected", "installed", "upgraded", "backup_verified",
            "uninstalled", "restored", "directory_empty", "reinstalled", "password_removed", "service_removed",
        )
        hashes = ("original_sha256", "backup_sha256", "restored_sha256")
        digest = hashlib.sha256(b"bindings").hexdigest()
        report = {**dict.fromkeys(checks, True), **dict.fromkeys(hashes, digest),
                  "sha256": {str(Path("C:/genesis/sys/bindings")): digest}}
        guest.check_admin(report)
        for key in checks:
            for value in (False, "true", None):
                with self.subTest(key=key, value=value), self.assertRaises(AssertionError):
                    guest.check_admin({**report, key: value})
        for key in hashes:
            with self.subTest(key=key), self.assertRaises(AssertionError):
                guest.check_admin({**report, key: "a" * 64})
        with self.assertRaises(AssertionError):
            guest.check_admin({**report, **dict.fromkeys(hashes, "z" * 64)})
        with self.assertRaises(AssertionError):
            guest.check_admin({**report, "sha256": {}})

    def test_admin_template_parses_without_executing(self):
        parser = (
            "$ErrorActionPreference='Stop'; "
            "[Console]::InputEncoding = [Text.Encoding]::UTF8; "
            "$null = [scriptblock]::Create([Console]::In.ReadToEnd())"
        )
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", parser],
            input=host.admin_script().encode("utf-8"), check=True, capture_output=True,
        )

    def test_admin_template_has_negative_cases_upgrade_restore_and_final_cleanup(self):
        marker = uuid4().hex
        with patch.object(host.os, "environ", {"XYTD_INSTALL_PASSWORD": marker}):
            script = host.admin_script()
        self.assertNotIn(marker, script)
        invocations = [line.strip() for line in script.splitlines() if line.strip().startswith("Invoke-Setup ")]
        self.assertEqual([line.split()[1] for line in invocations], [
            "empty_rejected", "wrong_rejected", "installed", "upgraded", "uninstalled", "reinstalled",
        ])
        self.assertEqual(invocations[0], "Invoke-Setup empty_rejected 1")
        self.assertIn("wrong_rejected 1", invocations[1])
        self.assertIn("[guid]::NewGuid()", invocations[1])
        self.assertEqual(invocations[3], "Invoke-Setup upgraded 0")
        self.assertIn("$r.original_sha256 -eq $r.backup_sha256", script)
        self.assertIn("$r.original_sha256 -eq $r.restored_sha256", script)
        for token in (
            "--silent", "--install-dir", "--genesis-dir", "--password", "--uninstall",
            "empty_rejected", "wrong_rejected", "upgraded", "bindings.xytd.bak",
            "original_sha256", "restored_sha256", "directory_empty", ".pw", "finally",
            "sc.exe delete XytdB3InstallOnce",
        ):
            with self.subTest(token=token):
                self.assertIn(token, script)
        wipe = script.index("[IO.File]::WriteAllBytes")
        self.assertLess(script.index("finally"), wipe)
        self.assertLess(wipe, script.index("Remove-Item -LiteralPath $pw"))
        self.assertNotIn("XYTD_INSTALL_PASSWORD", script)


class HostFlowTests(unittest.TestCase):
    def exercise(self, phases, reset, stop=None):
        trace, marker = [], uuid4().hex

        def offline(op, **fields):
            trace.append((op, fields.get("dpi")))
            if op == "stage":
                self.assertEqual(fields["secret"], marker)
                self.assertNotIn(marker, fields["script"])
            if op == "dpi":
                return {"LogPixels": fields["dpi"]}
            if op == "clean":
                return {"warnings": []}
            return {"State": "Off", "NICs": 0, "TestVhd": True}

        def run_guest(root, name):
            trace.append(("run", name))
            if name == stop:
                raise RuntimeError("模拟来宾失败")
            return {"ok": True}

        with patch.object(host, "offline", side_effect=offline), patch.object(host, "run_guest", side_effect=run_guest), \
                patch.object(Path, "open", return_value=io.BytesIO(b"setup")), patch.object(Path, "write_text") as write:
            rc = host.orchestrate(Path("evidence"), phases, reset, marker)
        text = write.call_args.args[0]
        self.assertNotIn(marker, text)
        self.assertEqual(rc, int(stop is not None))
        self.assertIs(json.loads(text)["ok"], stop is None)
        return trace

    def test_reset_is_opt_in_and_native_dpi_changes_between_runs(self):
        self.assertEqual(self.exercise("all", False), [
            ("check", None), ("stage", None), ("run", "verify_install"), ("clean", None),
            ("run", "s01_genesis"), ("dpi", 120), ("run", "dpi125"), ("dpi", 144), ("run", "dpi150"),
            ("dpi", 192), ("run", "dpi200"), ("dpi", 96), ("check", None),
        ])
        self.assertEqual(self.exercise("install", True)[0], ("reset", None))

    def test_failures_still_clean_stage_restore_dpi_and_recheck_hyperv(self):
        self.assertEqual(self.exercise("all", False, "verify_install")[-3:],
                         [("clean", None), ("dpi", 96), ("check", None)])
        self.assertEqual(self.exercise("dpi", False, "dpi150")[-3:],
                         [("run", "dpi150"), ("dpi", 96), ("check", None)])


class SummaryTests(unittest.TestCase):
    def setUp(self):
        self.final = dict(State="Off", NICs=0, TestVhd=True, LogPixels=96)
        self.groups = dict(install=["verify_install"], genesis=["s01_genesis"], dpi=["dpi125", "dpi150", "dpi200"])
        self.reports = {key: {"ok": True} for keys in self.groups.values() for key in keys}

    def test_json_preserves_selected_rounds_and_shutdown_evidence(self):
        for phase, keys in {**self.groups, "all": list(self.reports)}.items():
            reports = {key: self.reports[key] for key in keys}
            with self.subTest(phase=phase):
                summary = json.loads(json.dumps(host.summarize(phase, reports, self.final, [])))
                self.assertIs(summary["ok"], True)
                self.assertEqual(summary["phases"], phase)
                self.assertEqual(summary["reports"], reports)
                self.assertEqual(summary["final"], self.final)
                self.assertEqual(summary["warnings"], [])

    def test_missing_or_failed_round_cannot_pass(self):
        for key in self.reports:
            reports = self.reports.copy()
            del reports[key]
            for bad in (None, {}, {"ok": False}, {"ok": "false"}):
                if bad is not None:
                    reports[key] = bad
                with self.subTest(round=key, bad=bad):
                    self.assertIs(host.summarize("all", reports, self.final, [])["ok"], False)

    def test_requires_disconnected_powered_off_test_disk_and_restored_dpi(self):
        for key, value in dict(State="Running", NICs=1, TestVhd=False, LogPixels=192).items():
            final = {**self.final, key: value}
            with self.subTest(key=key):
                self.assertIs(host.summarize("all", self.reports, final, [])["ok"], False)
                del final[key]
                self.assertIs(host.summarize("all", self.reports, final, [])["ok"], False)
        warnings = ["残留服务已兜底清理"]
        summary = host.summarize("all", self.reports, self.final, warnings)
        self.assertIs(summary["ok"], False)
        self.assertEqual(summary["warnings"], warnings)
