"""E105 填铜后生成空的 misc/signal/none 层，删除作用域为全工单。"""

import unittest

from tests.gold_area_fake import FakeGenesis
from xytd_cam.modules.gold_area import GoldAreaService
from xytd_cam.ui.contracts import GoldAreaRequest, LayerMeta


def _backup(name="ct-+++"):
    return LayerMeta(name, "misc", "signal", "none")


class _E105(FakeGenesis):
    def __init__(self, fault=""):
        super().__init__()
        self.fault = fault
        self.reads = []
        self.deleted = []
        self.matrix_reads = []
        self.pending = False

    def get_active_context(self, *, live=False):
        assert live
        changed = self.fault == "page" or (self.fault == "late_page" and self.reads.count(("pnl", "ct-+++")) > 1)
        return "JobX", "edit" if changed else self.opened

    def list_steps(self, job, *, fresh=False):
        if not fresh:
            return ("pnl",)
        if self.reads and self.fault == "new_step":
            return self.steps + ("added",)
        return self.steps

    def list_layers(self, job, **kwargs):
        self.matrix_reads.append(kwargs.get("fresh") and kwargs.get("strict_metadata"))
        return super().list_layers(job, **kwargs)

    def do_info(self, args, *, units):
        if args.endswith(" -d FEAT_HIST"):
            _, step, layer = args.split()[3].split("/")
            self.reads.append((step, layer))
            hist = {"gFEAT_HIST" + key: "0" for key in ("line", "arc", "surf", "text", "pad", "total")}
            if self.fault == "second" and step == "edit" and self.reads.count((step, layer)) > 1:
                hist["gFEAT_HISTtotal"] = "1"
            if self.fault == "missing":
                del hist["gFEAT_HISTarc"]
            if self.fault == "contradiction":
                hist["gFEAT_HISTpad"] = "1"
            if self.fault == "interrupt":
                raise EOFError()
            return hist
        matrix = super().do_info(args, units=units)
        matrix["gROWpolarity"] = ["negative" if self.fault == "negative" and row.name.endswith("+++")
                                  else "positive" for row in self.layers]
        return matrix

    def do_info_text(self, args, units="mm"):
        assert args.endswith(" -d FEATURES")
        layer = args.split()[3].split("/")[-1]
        if self.fault == "wrong_layer":
            layer = "other"
        if self.fault == "matrix" and not self.pending:
            self.layers.reverse()
            self.pending = True
        header = f"### Layer - {layer} features data ###\n"
        return header + ("#P 1 2 r100 P 0" if self.fault == "nonempty" else "")

    def com(self, command, **params):
        if command == "delete_layer" and params["layer"].endswith("+++"):
            self.deleted.append(params["layer"])
            if self.fault == "residual":
                return "0", ""
            if self.fault == "rejected":
                return "7", "locked"
        result = super().com(command, **params)
        if command == "sel_all_feat" and self.fault == "collision":
            self.layers.append(_backup())
        if command == "sel_cut_data":
            if self.fault == "late":
                self.pending = True
            else:
                self.layers.append(_backup(self.work_layer + "+++"))
            if self.fault == "extra":
                self.layers.append(LayerMeta("external"))
        if command == "sel_clear_feat" and self.pending and self.fault == "late":
            self.layers.append(_backup())
            self.pending = False
        if command == "sel_clear_feat" and self.fault == "replace" and _backup() in self.layers:
            self.layers[self.layers.index(_backup())] = LayerMeta("ct-+++")
        return result


class EmptyBackupTests(unittest.TestCase):
    def compute(self, client):
        return GoldAreaService(client).compute(GoldAreaRequest("JobX", "pnl"))

    def test_single_and_double_can_compute_twice(self):
        for double in (False, True):
            with self.subTest(double=double):
                client = _E105()
                if not double:
                    client.layers = [row for row in client.layers if row.name not in ("gbl", "cb")]
                original = client.layers.copy()
                names = ["ct-+++", "cb-+++"] if double else ["ct-+++"]
                for _ in range(2):
                    result = self.compute(client)
                    self.assertTrue(result.ok, result.message)
                    self.assertEqual(result.area_mm2, 1234.56)
                    self.assertEqual(client.layers, original)
                self.assertEqual(client.deleted, names * 2)
                self.assertTrue(all(client.matrix_reads))
                for name in names:
                    for step in client.steps:
                        self.assertGreaterEqual(client.reads.count((step, name)), 4)

    def test_unknown_or_changed_backups_are_never_deleted(self):
        for fault in ("second", "nonempty", "wrong_layer", "missing", "contradiction", "new_step",
                      "extra", "late", "late_page", "matrix", "interrupt", "negative"):
            with self.subTest(fault=fault):
                client = _E105(fault)
                client.layers = [row for row in client.layers if row.name not in ("cb", "gbl")]
                result = self.compute(client)
                self.assertIn(_backup(), client.layers)
                self.assertEqual(client.deleted, [])
                self.assertIn("ct-+++", result.message + " ".join(result.cleanup_notes))
                if fault in ("interrupt", "late_page"):
                    self.assertFalse(result.ok)
                    self.assertFalse(any(c.args[0] in ("exposed_area", "delete_layer")
                                         for c in client.calls.com.call_args_list))

    def test_preexisting_or_occupied_during_selection_stops_cut(self):
        for fault in ("existing", "collision"):
            with self.subTest(fault=fault):
                client = _E105(fault)
                if fault == "existing":
                    client.layers.append(_backup())
                self.assertFalse(self.compute(client).ok)
                self.assertIn(_backup(), client.layers)
                self.assertEqual(client.deleted, [])
                self.assertFalse(any(c.args[0] == "sel_cut_data" for c in client.calls.com.call_args_list))

    def test_no_retry_after_rejected_or_unconfirmed_delete(self):
        for fault in ("residual", "rejected"):
            with self.subTest(fault=fault):
                client = _E105(fault)
                result = self.compute(client)
                self.assertEqual(client.deleted.count("ct-+++"), 1)
                self.assertIn(_backup(), client.layers)
                self.assertIn("ct-+++", result.message + " ".join(result.cleanup_notes))

    def test_replaced_signal_never_falls_back_to_ordinary_cleanup(self):
        client = _E105("replace")
        result = self.compute(client)
        self.assertIn(LayerMeta("ct-+++"), client.layers)
        self.assertNotIn("ct-+++", client.deleted)
        self.assertIn("ct-+++", result.message)

    def test_failed_cut_does_not_authorize_signal_cleanup(self):
        client = _E105()
        client.cut_status = "9"
        result = self.compute(client)
        self.assertFalse(result.ok)
        self.assertIn(_backup(), client.layers)
        self.assertEqual(client.deleted, [])

    def test_wrong_page_blocks_even_without_a_signal_backup(self):
        for client in (_E105("page"), FakeGenesis()):
            with self.subTest(client=type(client)):
                if type(client) is FakeGenesis:
                    client.get_active_context = lambda **kw: ("another", "pnl")
                self.assertFalse(self.compute(client).ok)
                issued = {c.args[0] for c in client.calls.com.call_args_list}
                self.assertFalse(issued.intersection({"flatten_layer", "sel_cut_data", "exposed_area", "delete_layer"}))

    def test_scope_change_after_selection_never_cuts(self):
        class Drift(FakeGenesis):
            def com(self, command, **params):
                reply = super().com(command, **params)
                if command == "sel_all_feat":
                    if change == "step":
                        self.opened = "edit"
                    elif change == "work":
                        self.work_layer = "gtl"
                    else:
                        self.affected_layers = ["gtl"]
                return reply

        for change in ("step", "work", "affect"):
            with self.subTest(change=change):
                client = Drift()
                self.assertFalse(self.compute(client).ok)
                commands = {c.args[0] for c in client.calls.com.call_args_list}
                self.assertFalse({"sel_cut_data", "exposed_area"}.intersection(commands))

    def test_interrupted_checks_stop_before_cleanup_or_next_face(self):
        class Interrupted(_E105):
            def do_info_text(self, args, units="mm"):
                if self.fault == "features":
                    raise OSError("pipe")
                return super().do_info_text(args, units)

            def list_layers(self, job, **kwargs):
                if self.fault == "matrix_eof" and _backup() in self.layers:
                    self.fault = ""
                    raise EOFError()
                return super().list_layers(job, **kwargs)

        for fault in ("features", "matrix_eof"):
            with self.subTest(fault=fault):
                client = Interrupted(fault)
                self.assertFalse(self.compute(client).ok)
                commands = [c.args[0] for c in client.calls.com.call_args_list]
                self.assertEqual(commands.count("flatten_layer"), 1)
                self.assertFalse({"delete_layer", "exposed_area"}.intersection(commands))

    def test_backup_arriving_during_final_scope_read_is_not_ours(self):
        class DuringRead(_E105):
            def get_editor_layer_state(self, *, strict=False):
                result = super().get_editor_layer_state(strict=strict)
                if strict and self.calls.com.call_args.args[0] == "sel_all_feat":
                    self.layers.append(_backup())
                return result

        client = DuringRead()
        self.assertFalse(self.compute(client).ok)
        self.assertIn(_backup(), client.layers)
        self.assertNotIn("sel_cut_data", [c.args[0] for c in client.calls.com.call_args_list])
        self.assertFalse(client.deleted)

    def test_changed_target_or_page_between_deletions_is_not_touched(self):
        class Replaced(FakeGenesis):
            def com(self, command, **params):
                result = super().com(command, **params)
                if command == "delete_layer" and params["layer"] == "ct-":
                    if switch_page:
                        self.opened = "edit"
                    else:
                        idx = next(i for i, row in enumerate(self.layers) if row.name == "cb-")
                        self.layers[idx] = LayerMeta("cb-", "misc", "signal", "none")
                return result

        for switch_page in (True, False):
            with self.subTest(switch_page=switch_page):
                client = Replaced()
                result = self.compute(client)
                self.assertIn("cb-", [row.name for row in client.layers])
                self.assertEqual([c.kwargs["layer"] for c in client.calls.com.call_args_list
                                  if c.args[0] == "delete_layer"], ["ct-"])
                self.assertTrue(result.cleanup_notes)
                if switch_page:
                    self.assertFalse(result.ok)

    def test_removed_copper_or_changed_mask_prevents_area(self):
        class Missing(FakeGenesis):
            def com(self, command, **params):
                response = super().com(command, **params)
                if command == "sel_cut_data" and self.work_layer == "ct-":
                    self.layers = [row for row in self.layers if row.name != name]
                return response

        for name in ("gtl", "ct"):
            with self.subTest(name=name):
                client = Missing()
                self.assertFalse(self.compute(client).ok)
                self.assertNotIn("exposed_area", [c.args[0] for c in client.calls.com.call_args_list])
