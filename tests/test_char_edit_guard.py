"""转圆点字覆盖选区后、删旧前的现场变化。"""
from __future__ import annotations

import copy
import unittest

from xytd_cam.modules.char_edit import CharEditService
from xytd_cam.contracts import CharEditRequest

if __package__:
    from .char_edit_fake import _SimFeature, _SimGenesisClient
else:
    from char_edit_fake import _SimFeature, _SimGenesisClient


class _LateChange(_SimGenesisClient):
    def __init__(self, fault):
        line = _SimFeature("L", (10, 1, 14, 1), "r125", tag="frame")
        super().__init__(extra_unselected_features=[line])
        self.fault = fault
        self.covered = False
        self.affected_reads = 0
        self.injected = False
        self.changed_layer = ""

    def com(self, command, **params):
        answer = super().com(command, **params)
        if command == "sel_ref_feat":
            self.covered = True
        if self.covered and command == "get_affect_layer":
            self.affected_reads += 1
            if self.affected_reads == 1:
                self._inject()
        if self.fault == "count" and self.affected_reads and command == "get_select_count":
            self._switch_selection()
        if self.fault == "lost_reply" and command == "sel_delete":
            self.injected = True
            raise EOFError("未收到删除回执")
        return answer

    def _switch_selection(self):
        self._selected = [("gto", 1)]
        self.injected = True

    def _inject(self):
        if self.fault == "selection":
            self._switch_selection()
        elif self.fault == "background":
            self.layers["gto"][1].coords = (11, 1, 14, 1)
            self.injected = True
        elif self.fault in ("ceorg", "cestg"):
            self.changed_layer, = (k for k in self.layers if k.startswith(f"xytd_{self.fault}_"))
            self.layers[self.changed_layer][0] = _SimFeature("P", (9, 9), "r150", tag="foreign")
            self.injected = True

    def do_info_text(self, args, units="mm"):
        data = super().do_info_text(args, units)
        if self.covered and args.endswith("/gto -d FEATURES") and self.fault == "step":
            self.active_step = "pnl"
            self.injected = True
        if self.affected_reads and args.endswith("/gto -d FEATURES -o select") and self.fault == "read":
            self.injected = True
            raise EOFError("选区回读中断")
        return data


class CharEditGuardTests(unittest.TestCase):
    request = CharEditRequest("job1", "edit", "gto", direction="X")

    def test_polling_never_reads_features_from_another_page(self):
        for job, step in (("job2", "edit"), ("job1", "pnl"), ("", "")):
            with self.subTest(job=job, step=step):
                client = _SimGenesisClient(job=job, step=step)
                info = CharEditService(client).inspect_selection("job1", "edit")
                self.assertEqual(info.status, "unsupported")
                self.assertTrue(info.message)
                self.assertEqual((info.height, info.dot_diameter, info.spacing), (None, None, None))
                self.assertEqual(client.calls, [("get_active_context", {"live": True})])

    def test_changed_inputs_after_cover_abort_before_delete(self):
        for fault in ("selection", "count", "background", "ceorg", "cestg", "step", "read"):
            with self.subTest(fault=fault):
                client = _LateChange(fault)
                expected = copy.deepcopy(client.layers["gto"])
                if fault == "background":
                    expected[1].coords = (11, 1, 14, 1)
                result = CharEditService(client).run(self.request)
                self.assertTrue(client.injected, result.message)
                self.assertFalse(result.ok)
                self.assertEqual(client.layers["gto"], expected)
                self.assertFalse(any(cmd == "sel_delete" for cmd, _ in client.calls))
                self.assertFalse(any(cmd == "sel_copy_other" and params["target_layer"] == "gto"
                                     for cmd, params in client.calls))
                if fault == "step":
                    self.assertFalse(any(cmd == "delete_layers_quietly" for cmd, _ in client.calls))
                if client.changed_layer:
                    self.assertIn(client.changed_layer, result.message)
                    self.assertEqual(client.layers[client.changed_layer][0].tag, "foreign")

    def test_select_is_last_read_and_missing_delete_receipt_is_not_retried(self):
        client = _LateChange("lost_reply")
        result = CharEditService(client).run(self.request)
        self.assertTrue(client.injected)
        self.assertFalse(result.ok)
        index, = (i for i, (cmd, _) in enumerate(client.calls) if cmd == "sel_delete")
        command, params = client.calls[index - 1]
        self.assertEqual(command, "do_info_text")
        self.assertEqual(params["args"], "-t layer -e job1/edit/gto -d FEATURES -o select")
        self.assertFalse(any(cmd == "sel_copy_other" for cmd, _ in client.calls[index:]))
        self.assertEqual([x.tag for x in client.layers["gto"]], ["frame"])
        backup, = (n for n in client.layers if n.startswith("xytd_ceorg_"))
        self.assertEqual([x.tag for x in client.layers[backup]], ["orig_text"])
        self.assertIn(backup, result.message)
        self.assertIn("不要重复执行", result.message)
