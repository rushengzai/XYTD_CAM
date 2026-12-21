from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.output_tgz import OutputTgzService, default_job_cam_dir
from xytd_cam.ui.contracts import OutputTgzContext, OutputTgzRequest, OutputTgzResult


class OutputTgzTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(scratch.cleanup)
        self.target = Path(scratch.name).resolve() / "nested" / "export"
        temp = patch.dict(os.environ, {"TEMP": str(self.target.parent.parent)})
        temp.start()
        self.addCleanup(temp.stop)
        self.posix_dir = self.target.as_posix() + "/"
        self.transport = Mock()
        self.client = GenesisClient()
        self.client.com = self.transport.com
        self.client.get_active_context = self.transport.get_active_context
        self.service = OutputTgzService(self.client)

    def export_call(self, overwrite="yes"):
        path = self.client.com.call_args.kwargs["path"]
        self.assertTrue(path.endswith("/"))
        self.assertNotEqual(path, self.posix_dir)
        self.assertFalse(Path(path).exists())
        return call("export_job", submode="full", mode="tar_gzip", overwrite=overwrite,
                    path=path, job="JobX")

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
                (Path(params["path"]) / archive.name).write_bytes(b"test tgz payload")
            return "0", ""

        self.client.com.side_effect = genesis_reply
        result = self.service.run(OutputTgzRequest(" JobX ", f" {self.target} "))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.output_dir, self.posix_dir)
        self.assertTrue(Path(result.output_file).samefile(archive))
        self.assertEqual(result.file_size_bytes, archive.stat().st_size)
        self.assertEqual(self.client.com.call_args_list, [self.export_call()])

    def test_optional_save_and_overwrite_with_no_reported_archive(self):
        self.client.com.return_value = ("0", "")
        result = self.service.run(OutputTgzRequest("JobX", str(self.target), overwrite=False, save_before_export=True))
        self.assertFalse(result.ok)
        self.assertIn("JobX.tgz".lower(), result.message)
        self.assertEqual((result.output_file, result.file_size_bytes), ("", 0))
        self.assertEqual(self.client.com.call_args_list, [
            call("save_job", job="JobX", override="no"), self.export_call(overwrite="no"),
        ])

    def test_old_empty_and_wrong_archive_cannot_count_as_export(self):
        self.target.mkdir(parents=True)
        old = self.target / "jobx.tgz"
        old.write_bytes(b"old")

        def reply(command, **params):
            if command == "export_job" and name:
                (Path(params["path"]) / name).write_bytes(payload)
            return "0", ""

        self.client.com.side_effect = reply
        for name, payload in (("", b""), ("JobX.tgz", b""), ("JobY.tgz", b"other")):
            with self.subTest(name=name):
                result = self.service.run(OutputTgzRequest("JobX", str(self.target)))
                self.assertFalse(result.ok)
                self.assertEqual(old.read_bytes(), b"old")

    def test_staged_tgz_reports_the_delivered_filename_and_size(self):
        job = "2S43556A0"
        target = self.target / "中文料号" / job
        archive_name = f"{job.lower()}.tgz"
        staging_dirs = []

        def genesis_reply(command, **params):
            if command == "export_job":
                staging = Path(params["path"])
                staging_dirs.append(staging)
                (staging / archive_name).write_bytes(b"tgz archive")
            return "0", ""

        self.client.com.side_effect = genesis_reply
        with patch.dict(os.environ, {"TEMP": str(self.target.parent)}):
            for auto_sort, folder in ((True, target / "A0" / "CAM"), (False, target)):
                with self.subTest(auto_sort=auto_sort):
                    result = self.service.run(OutputTgzRequest(job, str(target), auto_sort=auto_sort))
                    self.assertTrue(result.ok, result.message)
                    self.assertEqual(result.output_dir, folder.as_posix())
                    self.assertEqual(result.output_file, (folder / archive_name).as_posix())
                    self.assertEqual(result.sorted_paths, (result.output_file,))
                    self.assertEqual(result.file_size_bytes, len(b"tgz archive"))
                    self.assertEqual(Path(result.output_file).read_bytes(), b"tgz archive")
                    self.assertEqual(staging_dirs[-1].parent, self.target.parent)
                    self.assertFalse(staging_dirs[-1].exists())
            existing = target / "A0" / "CAM" / archive_name
            existing.write_bytes(b"previous archive")
            with self.assertLogs("xytd_cam.modules.output_tgz", "ERROR"):
                result = self.service.run(OutputTgzRequest(job, str(target), overwrite=False, auto_sort=True))
            self.assertFalse(result.ok)
            self.assertIn("已存在同名 TGZ", result.message)
            self.assertEqual(existing.read_bytes(), b"previous archive")
            self.assertFalse(staging_dirs[-1].exists())

    def test_export_failure_preserves_diagnostic(self):
        self.client.com.return_value = ("13", "archive locked")
        with self.assertLogs("xytd_cam.modules.output_tgz", "ERROR"):
            result = self.service.run(OutputTgzRequest("JobX", str(self.target)))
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
