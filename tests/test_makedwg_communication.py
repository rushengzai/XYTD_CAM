"""用真实 GenesisClient 和可控逐行传输核对单体图协议、异常及计时。"""

import unittest
from itertools import count
from pathlib import Path
from unittest.mock import Mock, patch

from xytd_cam.core.genesis_client import GenesisClient, GenesisCommunicationError
from xytd_cam.modules.makedwg import MakeDwgService
from xytd_cam.modules.makedwg_publish import DrawingPublisher
from xytd_cam.ui.contracts import MakeDwgRequest
from tests.temp_paths import temp_dir


class DrawingCommunicationTests(unittest.TestCase):
    def setUp(self):
        self.transport = Mock()
        self.client = GenesisClient(self.transport)
        self.publisher = DrawingPublisher(self.client, live=True)
        self.request = MakeDwgRequest("JobX", "edit", ("a",), False)

    def cleanup_layers(self, replies, *, steps=("edit",) * 3, fail_vof=False):
        sent = []
        pages = iter(steps)

        def send(line):
            command = line.split(" ", 1)[1] if line.startswith("@%#%@COM ") else line[5:].strip()
            if command.startswith("display_get_conf,"):
                path.write_text("job=JobX\nstep=" + next(pages), encoding="ascii")
                command = "display_get_conf"
            sent.append(command)
            if fail_vof and command == "VOF":
                raise OSError("pipe closed")

        self.transport.send_line.side_effect = send
        self.transport.recv_line.side_effect = replies
        with temp_dir() as directory:
            path = Path(directory) / "disp_conf"
            with patch("xytd_cam.core.genesis_client._temp_path", return_value=path):
                errors = self.publisher.cleanup(self.request, ("a1", "a2", "a3"), clear=False)
        self.assertFalse(self.client._command_scope_active)
        return sent, "\n".join(errors)

    def test_cleanup_keeps_live_reads_and_individual_delete_status(self):
        sent, errors = self.cleanup_layers(["0", ""] * 3 + ["7", "denied"] + ["0", ""] * 2)
        self.assertEqual(sent, ["display_get_conf", "VOF", "delete_layer,layer=a1",
                                "display_get_conf", "delete_layer,layer=a2",
                                "display_get_conf", "delete_layer,layer=a3", "VON"])
        self.assertIn("a2", errors)
        self.assertIn("denied", errors)
        self.assertFalse(self.client.communication_failed)

    def test_step_switch_or_unreadable_page_stops_before_next_delete(self):
        for status in ("0", "8"):
            with self.subTest(status=status):
                sent, errors = self.cleanup_layers(["0", ""] * 2 + [status, ""], steps=("edit", "pnl"))
                self.assertEqual(sent, ["display_get_conf", "VOF", "delete_layer,layer=a1",
                                        "display_get_conf", "VON"])
                self.assertIn("a2、a3", errors)

    def test_failed_vof_does_not_delete_or_retry(self):
        sent, errors = self.cleanup_layers(["0", ""], fail_vof=True)
        self.assertEqual(sent, ["display_get_conf", "VOF"])
        self.assertIn("a1、a2、a3", errors)
        self.assertTrue(self.client.communication_failed)

    def test_incomplete_delete_reply_stops_without_sending_von(self):
        sent, errors = self.cleanup_layers(["0", "", "0", EOFError("closed")])
        self.assertEqual(sent, ["display_get_conf", "VOF", "delete_layer,layer=a1"])
        self.assertIn("a1", errors)
        self.assertIn("a2、a3", errors)
        self.assertIn("未恢复 VON", errors)
        self.assertTrue(self.client.communication_failed)

    def test_single_summary_includes_nested_costs_without_payload_or_reply(self):
        self.transport.recv_line.side_effect = ["0", "", "9", "private_reply"]
        with self.assertLogs("xytd_cam.core.genesis_client", level="INFO") as logs, patch(
                "xytd_cam.core.genesis_client.time.perf_counter_ns", side_effect=count(0, 1000000)):
            with self.client.time_commands("makedwg.timing action=run"):
                self.client.com("info", args="-t layer -e private_job -d LIMITS")
                with self.client.time_commands("layout"):
                    self.client.vof()
                    self.assertEqual(self.client.com("sel_clear_feat"), ("9", "private_reply"))
                self.client.von()
        summary, = [row for row in logs.output if "makedwg.timing" in row]
        self.assertIn("wall_ms=9.000 io_ms=4.000 requests=2 one_way=2 errors=1", summary)
        self.assertIn("stage_io_ms=[main=2.000 layout=2.000]", summary)
        for command in ("info.LIMITS", "VOF", "sel_clear_feat", "VON"):
            self.assertIn(command + "=1/1.000/1.000", summary)
        self.assertNotIn("private", summary)
        self.assertIsNone(self.client._timing)

    def test_failed_preview_reports_incomplete_reply_without_more_commands(self):
        self.transport.recv_line.side_effect = ["0", EOFError("closed")]
        with self.assertLogs("xytd_cam.core.genesis_client", level="INFO") as logs, patch(
                "xytd_cam.core.genesis_client._temp_path", return_value=Mock()):
            result = MakeDwgService(self.client).preview_layout(self.request)
        self.assertFalse(result.ok)
        self.assertTrue(self.client.communication_failed)
        self.transport.send_line.assert_called_once()
        summary, = [row for row in logs.output if "makedwg.timing action=preview_layout" in row]
        self.assertIn("requests=1 one_way=0 errors=1", summary)
        self.assertIn("display_get_conf=1/", summary)

    def test_timing_failure_does_not_change_reply_or_mask_transport_failure(self):
        self.transport.recv_line.side_effect = ["0", "mm", EOFError("closed")]
        with self.assertLogs("xytd_cam.core.genesis_client", level="INFO"), patch(
                "xytd_cam.core.genesis_client._CommandTiming.report", side_effect=OSError("log unavailable")) as report:
            with self.client.time_commands("run"):
                self.assertEqual(self.client.get_units(), "mm")
            with self.assertRaisesRegex(GenesisCommunicationError, "closed"):
                with self.client.time_commands("run"):
                    self.client.get_units(fresh=True)
        self.assertEqual(report.call_count, 2)
        self.assertIsNone(self.client._timing)

    def test_broken_timer_cannot_hide_a_lost_channel_or_change_a_success(self):
        for target in ("_CommandTiming.record", "time.perf_counter_ns"):
            with self.subTest(target=target), self.assertLogs("xytd_cam.core.genesis_client", level="INFO"), patch(
                    "xytd_cam.core.genesis_client." + target, side_effect=RuntimeError("diagnostics")):
                client = GenesisClient(self.transport)
                self.transport.reset_mock()
                self.transport.recv_line.side_effect = ["0", "mm", EOFError("closed")]
                with client.time_commands("run"):
                    self.assertEqual(client.get_units(), "mm")
                    with self.assertRaisesRegex(GenesisCommunicationError, "closed"):
                        client.get_units(fresh=True)
                    self.assertTrue(client.communication_failed)
                    with self.assertRaisesRegex(GenesisCommunicationError, "closed"):
                        client.get_units()
                self.assertEqual(self.transport.send_line.call_count, 2)
                self.assertIsNone(client._timing)
