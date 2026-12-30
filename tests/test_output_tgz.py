from __future__ import annotations

import gzip
import io
import os
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.output_tgz import OutputTgzService, default_job_cam_dir
from xytd_cam.contracts import OutputTgzContext, OutputTgzRequest, OutputTgzResult
from tests.temp_paths import temp_dir


def _tar(data=b"matrix", *, fmt=tarfile.GNU_FORMAT, name="jobx/matrix/matrix"):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w", format=fmt) as archive:
        directory = tarfile.TarInfo("jobx/steps/")
        directory.type = tarfile.DIRTYPE
        archive.addfile(directory)
        if data is not None:
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
    return stream.getvalue()


def _tgz():
    return gzip.compress(_tar(), mtime=0)


class OutputTgzTests(unittest.TestCase):
    def setUp(self):
        # 发布检查会把 TEMP 指向仓库，归档用例单独使用系统用户临时目录。
        base = Path(os.environ["LOCALAPPDATA"]) / "Temp" if os.name == "nt" else Path(tempfile.gettempdir())
        self.enterContext(patch("tests.temp_paths._BASE", base.resolve()))
        scratch = temp_dir()
        self.addCleanup(scratch.cleanup)
        self.target = Path(scratch.name).resolve() / "nested" / "export"
        self.enterContext(patch.dict(os.environ, {"TEMP": str(self.target.parent.parent)}))
        # 防止 tempfile 缓存本用例结束后即被删除的 TEMP 路径。
        self.enterContext(patch.object(tempfile, "tempdir", tempfile.tempdir))
        self.posix_dir = self.target.as_posix() + "/"
        self.transport = Mock()
        self.client = GenesisClient()
        self.client.com = self.transport.com
        self.client.vof = self.transport.vof
        self.client.von = self.transport.von
        self.client.get_active_context = self.transport.get_active_context
        self.service = OutputTgzService(self.client)

    def export_call(self):
        path = self.client.com.call_args.kwargs["path"]
        self.assertTrue(path.endswith("/"))
        self.assertNotEqual(path, self.posix_dir)
        self.assertFalse(Path(path).exists())
        return call("export_job", submode="full", mode="tar_gzip", overwrite="yes",
                    path=path, job="JobX")

    @staticmethod
    def _successful_reply(command, **params):
        if command == "export_job":
            (Path(params["path"]) / "JobX.tgz").write_bytes(_tgz())
        return "0", ""

    def test_save_and_export_share_one_command_scope(self):
        self.client.com.side_effect = self._successful_reply
        result = self.service.run(OutputTgzRequest("JobX", str(self.target)))
        self.assertTrue(result.ok, result.message)
        export = self.export_call()
        self.assertEqual(self.transport.mock_calls, [
            call.vof(), call.com("save_job", job="JobX", override="no"),
            call.com(*export.args, **export.kwargs), call.von(),
        ])

    def test_unchecked_job_preserves_e105_status_and_restores_von(self):
        self.client.com.return_value = ("112070", "Job not checked out")
        with self.assertLogs("xytd_cam.modules.output_tgz", "ERROR"):
            result = self.service.run(OutputTgzRequest("JobX", str(self.target), save_before_export=True))
        self.assertIs(result.ok, False)
        self.assertRegex(result.message, "保存工单失败：.*112070：Job not checked out")
        self.assertEqual(self.transport.mock_calls, [
            call.vof(), call.com("save_job", job="JobX", override="no"), call.von(),
        ])

    def test_von_failure_blocks_delivery_and_preserves_previous_archive(self):
        self.target.mkdir(parents=True)
        old = self.target / "JobX.tgz"
        old.write_bytes(b"previous archive")
        self.client.com.side_effect = self._successful_reply
        self.client.von.side_effect = OSError("connection lost")
        with self.assertLogs("xytd_cam.modules.output_tgz", "ERROR"):
            result = self.service.run(OutputTgzRequest("JobX", str(self.target)))
        self.assertIs(result.ok, False)
        self.assertIn("无法恢复 VON：connection lost", result.message)
        self.assertEqual(result.output_file, "")
        self.assertEqual(old.read_bytes(), b"previous archive")
        self.client.von.assert_called_once_with()
        self.assertEqual(self.client.com.call_args, self.export_call())

    def test_default_output_root_order(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(default_job_cam_dir(" JobX "), "D:/job/JOBX/JOBX_CAM/")
        with patch.dict(os.environ, {"XYTD_JOB_EXPORT_ROOT": "D:/custom/root/"}):
            self.assertEqual(default_job_cam_dir("JobX"), "D:/custom/root/JOBX/JOBX_CAM/")
            self.assertEqual(default_job_cam_dir("JobX", "E:/explicit/"), "E:/explicit/JOBX/JOBX_CAM/")

    def test_load_context_combines_explicit_arguments_and_environment(self):
        with patch.dict(os.environ, {"job": " JobX ", "step": " Edit "}, clear=True):
            self.assertEqual(self.service.load_context(), OutputTgzContext(
                "JobX", "Edit", "D:/job/JOBX/JOBX_CAM/", "JobX.tgz",
            ))
            explicit = OutputTgzService(self.client, job="Other", export_root="D:/exports")
            self.assertEqual(explicit.load_context(), OutputTgzContext(
                "Other", "Edit", "D:/exports/OTHER/OTHER_CAM/", "Other.tgz",
            ))
        self.client.get_active_context.assert_not_called()

    def test_load_context_falls_back_and_rejects_explicit_empty_argument(self):
        self.client.get_active_context.return_value = ("GatewayJob", "pnl")
        with patch.dict(os.environ, {"JOB": "JobX"}, clear=True):
            self.assertEqual(self.service.load_context(), OutputTgzContext(
                "JobX", "pnl", "D:/job/JOBX/JOBX_CAM/", "JobX.tgz",
            ))
            with self.assertRaisesRegex(RuntimeError, "未提供有效"):
                OutputTgzService(self.client, step=" ").load_context()
        self.client.get_active_context.assert_called_once_with()

    def test_export_in_inch_mode_reads_archive_without_editor_unit_commands(self):
        archive = self.target / "JOBX.tgz"

        def genesis_reply(command, **params):
            if command == "get_units":
                return "0", " INCH "
            if command == "units":
                return "142001", "Graphic Editor Step group required"
            if command == "export_job":
                self.assertTrue(self.target.is_dir())
                (Path(params["path"]) / archive.name).write_bytes(_tgz())
            return "0", ""

        self.client.com.side_effect = genesis_reply
        result = self.service.run(OutputTgzRequest(" JobX ", f" {self.target} ", save_before_export=False))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.output_dir, self.posix_dir)
        self.assertTrue(Path(result.output_file).samefile(archive))
        self.assertEqual(result.file_size_bytes, archive.stat().st_size)
        self.assertIn("归档可能仅含磁盘版本，请核对未保存的修改。", result.message)
        self.assertEqual(self.client.com.call_args_list, [self.export_call()])

    def test_default_save_then_export_with_no_reported_archive(self):
        self.client.com.return_value = ("0", "")
        request = OutputTgzRequest("JobX", str(self.target))
        self.assertTrue(request.save_before_export)
        self.assertFalse(request.auto_sort)
        self.assertFalse(hasattr(request, "overwrite"))
        result = self.service.run(request)
        self.assertFalse(result.ok)
        self.assertIn("JobX.tgz".lower(), result.message)
        self.assertEqual((result.output_file, result.file_size_bytes), ("", 0))
        self.assertEqual(self.client.com.call_args_list, [
            call("save_job", job="JobX", override="no"), self.export_call(),
        ])

    def test_old_empty_and_wrong_archive_cannot_count_as_export(self):
        def reply(command, **params):
            if command == "export_job" and name:
                (Path(params["path"]) / name).write_bytes(payload)
            return "0", ""

        self.client.com.side_effect = reply
        for auto_sort, folder in ((False, self.target), (True, self.target / "A0" / "CAM")):
            folder.mkdir(parents=True)
            old = folder / "jobx.tgz"
            old.write_bytes(b"old")
            for name, payload in (("", b""), ("JobX.tgz", b""), ("JobY.tgz", b"other")):
                with self.subTest(name=name, auto_sort=auto_sort):
                    result = self.service.run(OutputTgzRequest("JobX", str(self.target), auto_sort=auto_sort))
                    self.assertFalse(result.ok)
                    self.assertEqual(old.read_bytes(), b"old")

    def test_staged_tgz_replaces_previous_direct_or_sorted_and_reports_filename_and_size(self):
        job = "2S43556A0"
        target = self.target / "中文料号" / job
        archive_name = f"{job.lower()}.tgz"
        staging_dirs = []

        def genesis_reply(command, **params):
            if command == "export_job":
                staging = Path(params["path"])
                staging_dirs.append(staging)
                (staging / archive_name).write_bytes(_tgz())
            return "0", ""

        self.client.com.side_effect = genesis_reply
        with patch.dict(os.environ, {"TEMP": str(self.target.parent)}):
            for auto_sort, folder in ((True, target / "A0" / "CAM"), (False, target)):
                with self.subTest(auto_sort=auto_sort):
                    folder.mkdir(parents=True, exist_ok=True)
                    (folder / archive_name).write_bytes(b"previous archive")
                    result = self.service.run(OutputTgzRequest(job, str(target), auto_sort=auto_sort))
                    self.assertTrue(result.ok, result.message)
                    self.assertEqual(result.output_dir, folder.as_posix())
                    self.assertEqual(result.output_file, (folder / archive_name).as_posix())
                    self.assertEqual(result.sorted_paths, (result.output_file,))
                    self.assertEqual(result.file_size_bytes, len(_tgz()))
                    self.assertEqual(Path(result.output_file).read_bytes(), _tgz())
                    self.assertEqual(staging_dirs[-1].parent, self.target.parent)
                    self.assertFalse(staging_dirs[-1].exists())

    def test_invalid_archive_never_replaces_previous_direct_or_sorted(self):
        raw = _tar(bytes(range(256)) * 16)
        good = gzip.compress(raw, mtime=0)
        end = 2 * tarfile.BLOCKSIZE + 4096
        bad_crc = good[:-8] + bytes([good[-8] ^ 1]) + good[-7:]
        bad_size = good[:-1] + bytes([good[-1] ^ 1])
        corrupt_header = raw[:512] + b"X" + raw[513:]
        cases = {
            "plain_tar": raw, "invalid": b"not gzip", "half": good[:len(good) // 2],
            "missing_footer": good[:-8], "crc": bad_crc, "length": bad_size,
            "not_tar": gzip.compress(b"plain"), "empty_tar": gzip.compress(bytes(10240)),
            "folders_only": gzip.compress(_tar(None)), "zero_file": gzip.compress(_tar(b"")),
            "bad_second_header": gzip.compress(corrupt_header),
            "bad_after_file": gzip.compress(raw[:end] + b"X" + raw[end + 1:]),
            "short_member": gzip.compress(raw[:end - 1]),
            "one_end_block": gzip.compress(raw[:end + 512]),
            "trailing_data": gzip.compress(raw + b"garbage"),
        }

        def reply(command, **params):
            self.assertEqual(command, "export_job")
            (Path(params["path"]) / "JobX.tgz").write_bytes(payload)
            return "0", ""

        self.client.com.side_effect = reply
        with self.assertLogs("xytd_cam.modules.output_tgz", "ERROR"):
            for auto_sort in (False, True):
                target = self.target / ("分拣" if auto_sort else "direct")
                folder = target / "A0" / "CAM" if auto_sort else target
                folder.mkdir(parents=True)
                old = folder / "JobX.tgz"
                old.write_bytes(good)
                for label, payload in cases.items():
                    with self.subTest(case=label, auto_sort=auto_sort):
                        self.client.com.reset_mock()
                        result = self.service.run(OutputTgzRequest(
                            "JobX", str(target), save_before_export=False, auto_sort=auto_sort,
                        ))
                        self.assertFalse(result.ok)
                        self.assertIn("归档损坏或不完整", result.message)
                        self.assertEqual((result.output_file, result.file_size_bytes, result.sorted_paths), ("", 0, ()))
                        self.assertEqual(self.client.com.call_args_list, [self.export_call()])
                        self.assertEqual(old.read_bytes(), good)
                        self.assertEqual(list(folder.iterdir()), [old])

    def test_saved_pax_and_gnu_long_paths_preserved_without_extracting(self):
        def reply(command, **params):
            if command == "export_job":
                (Path(params["path"]) / "JobX.tgz").write_bytes(payload)
            return "0", ""

        self.client.com.side_effect = reply
        for fmt in (tarfile.PAX_FORMAT, tarfile.GNU_FORMAT):
            with self.subTest(fmt=fmt):
                self.client.com.reset_mock()
                payload = gzip.compress(_tar(b"a" * 131073, fmt=fmt, name="jobx/" + "f" * 130))
                result = self.service.run(OutputTgzRequest("JobX", str(self.target)))
                self.assertTrue(result.ok, result.message)
                self.assertNotIn("未保存", result.message)
                self.assertEqual(self.client.com.call_args_list, [
                    call("save_job", job="JobX", override="no"), self.export_call(),
                ])
                self.assertEqual(Path(result.output_file).read_bytes(), payload)
                self.assertEqual(list(self.target.iterdir()), [Path(result.output_file)])

    def test_window_defaults_to_save_without_overwrite_switch(self):
        from xytd_cam.ui.tools.output_tgz_window import OutputTgzWindow

        context = OutputTgzContext("JobX", "Edit", self.posix_dir, "JobX.tgz")
        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            dialog = OutputTgzWindow(Mock(), context=context)
            self.addCleanup(dialog.close)
            self.assertFalse(hasattr(dialog, "opt_overwrite"))
            self.assertTrue(dialog.opt_save_first.is_checked())
            dialog._set_busy(True)
            self.assertFalse(dialog.opt_save_first.isEnabled())
            dialog._set_busy(False)
            self.assertTrue(dialog.opt_save_first.isEnabled())

    def test_success_banner_uses_submitted_save_choice(self):
        from xytd_cam.ui.tools.output_tgz_window import OutputTgzWindow

        for save in (False, True):
            with self.subTest(save=save):
                dialog = Mock(_busy=False)
                dialog._context.job = "JobX"
                dialog.dir_card.output_dir.return_value = self.posix_dir
                dialog.dir_card.auto_sort_enabled.return_value = False
                dialog.opt_save_first.is_checked.return_value = save
                path = self.posix_dir + "JobX.tgz"
                dialog._service.run.return_value = OutputTgzResult(
                    True, self.posix_dir, path, len(_tgz()), "TGZ 导出完成",
                )
                OutputTgzWindow._on_export(dialog)
                dialog.run_async.assert_called_once()
                work, = dialog.run_async.call_args.args
                callbacks = dialog.run_async.call_args.kwargs
                self.assertEqual(set(callbacks), {"on_success", "on_error"})
                dialog.opt_save_first.is_checked.return_value = not save
                callbacks["on_success"](work())
                dialog._service.run.assert_called_once_with(OutputTgzRequest(
                    "JobX", self.posix_dir, save_before_export=save, auto_sort=False,
                ))
                text, opened = dialog.show_result_banner.call_args.args
                self.assertEqual("未保存" in text, not save)
                self.assertIn(path, text)
                self.assertEqual(opened, path)
                dialog.show_error.assert_not_called()

    def test_export_failure_preserves_diagnostic(self):
        self.client.com.return_value = ("13", "archive locked")
        with self.assertLogs("xytd_cam.modules.output_tgz", "ERROR"):
            result = self.service.run(OutputTgzRequest("JobX", str(self.target), save_before_export=False))
        self.assertFalse(result.ok)
        self.assertRegex(result.message, "导出 TGZ 失败.*13.*archive locked")
        self.assertEqual(self.client.com.call_args_list, [self.export_call()])

    def test_save_failure_stops_before_export_or_unit_change(self):
        self.client.com.return_value = ("5", "read-only job")
        with self.assertLogs("xytd_cam.modules.output_tgz", "ERROR"):
            result = self.service.run(OutputTgzRequest("JobX", str(self.target), save_before_export=True))
        self.assertFalse(result.ok)
        self.assertRegex(result.message, "保存工单失败.*5.*read-only job")
        self.client.com.assert_called_once_with("save_job", job="JobX", override="no")

    def test_invalid_inputs_and_invalid_directory_do_not_call_genesis(self):
        for request in (OutputTgzRequest(" ", str(self.target)), OutputTgzRequest("JobX", " ")):
            self.assertFalse(self.service.run(request).ok)
        self.target.parent.mkdir()
        self.target.touch()
        with self.assertLogs("xytd_cam.modules.output_tgz", "ERROR"):
            self.assertFalse(self.service.run(OutputTgzRequest("JobX", str(self.target))).ok)
        self.client.com.assert_not_called()
