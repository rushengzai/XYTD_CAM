"""钻孔分析临时层在检查前后、切页和连续删除期间的归属保护。"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from xytd_cam.modules import drill_analysis as da
from xytd_cam.ui.contracts import DrillAnalysisRequest, LayerMeta

if __package__:
    from .drill_fakes import FakeDrillGenesis
else:
    from drill_fakes import FakeDrillGenesis


class DrillAnalysisCleanupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.enterContext(patch.object(da, "PROBE_DIR", self.directory))

    @staticmethod
    def _client():
        client = FakeDrillGenesis()
        client.temp_layers = ("f01+++", "1.txt+++")
        client.categories = {"pth2pth": ("PTH to PTH", 0)}
        return client

    def _run(self, client):
        result = da.DrillAnalysisService(client).run(DrillAnalysisRequest("JobX", "edit"))
        self.assertEqual(client.units, "inch")
        self.assertEqual(list(self.directory.iterdir()), [])
        return result

    def test_each_deletion_uses_a_new_strict_matrix(self):
        client = self._client()
        with patch.object(client, "list_layers", wraps=client.list_layers) as matrix:
            result = self._run(client)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(client.deleted, ["f01+++", "1.txt+++"])
        reads = [call for call in matrix.call_args_list
                 if call.kwargs.get("strict_metadata") and call.kwargs.get("fresh")]
        self.assertGreaterEqual(len(reads), 4)  # 检查前后各一次，再逐层读取。

    def test_incomplete_or_ambiguous_matrix_never_authorizes_delete(self):
        for phase in ("chklist_cupd", "chklist_run", "chklist_close"):
            for damage in ("missing", "short", "empty", "duplicate"):
                client = self._client()
                read = client.do_info

                def damaged(args, units):
                    data = read(args, units)
                    if phase in client.command_names():
                        if damage == "missing":
                            del data["gROWside"]
                        elif damage == "short":
                            data["gROWside"].pop()
                        elif damage == "empty":
                            data["gROWcontext"][-1] = " "
                        else:
                            data["gROWname"][-1] = data["gROWname"][-2].upper()
                    return data

                with self.subTest(phase=phase, damage=damage), patch.object(client, "do_info", damaged):
                    result = self._run(client)
                    self.assertFalse(result.ok)
                    self.assertIn("矩阵", result.message)
                    self.assertEqual(client.deleted, [])
                    self.assertEqual("chklist_run" in client.command_names(), phase != "chklist_cupd")

    def test_failed_run_or_close_does_not_authorize_layer_cleanup(self):
        for failed in ("chklist_run", "chklist_res_close", "chklist_close"):
            client = self._client()
            com = client.com

            def rejected(command, **params):
                reply = com(command, **params)
                return ("8", "rejected") if command == failed else reply

            with self.subTest(failed=failed), patch.object(client, "com", rejected):
                result = self._run(client)
                self.assertFalse(result.ok)
                self.assertIn(failed, result.message)
                self.assertIn("人工核对", result.message)
                self.assertEqual(client.deleted, [])

    def test_switch_during_matrix_read_or_between_closes_stops_cleanup(self):
        for during_close in (True, False):
            client = self._client()
            read = client.do_info
            com = client.com

            def switch_after_query(args, units):
                data = read(args, units)
                if "chklist_close" in client.command_names():
                    client.get_active_context = lambda **kw: ("JobX", "pnl")
                return data

            def switch_after_close(command, **params):
                reply = com(command, **params)
                if during_close and command == "chklist_res_close":
                    client.get_active_context = lambda **kw: ("JobY", "edit")
                return reply

            with self.subTest(during_close=during_close), patch.object(client, "do_info", switch_after_query), \
                    patch.object(client, "com", switch_after_close):
                result = self._run(client)
                self.assertFalse(result.ok)
                self.assertIn("已切换", result.message)
                self.assertEqual("chklist_close" in client.command_names(), not during_close)
                self.assertEqual(client.deleted, [])

    def test_between_deletes_rechecks_page_metadata_and_lost_reply(self):
        for mode in ("job", "step", "signal", "side", "lost", "failed"):
            client = self._client()
            com = client.com

            def change_after_first(command, **params):
                reply = com(command, **params)
                if command == "delete_layer" and len(client.deleted) == 1:
                    if mode == "job":
                        client.get_active_context = lambda **kw: ("JobY", "edit")
                    elif mode == "step":
                        client.get_active_context = lambda **kw: ("JobX", "pnl")
                    elif mode in ("signal", "side"):
                        kind = "signal" if mode == "signal" else "misc"
                        client.layers[-1] = LayerMeta("1.txt+++", "board", kind, "top")
                    elif mode == "lost":
                        raise EOFError()
                    else:
                        return "9", "unconfirmed"
                return reply

            with self.subTest(mode=mode), patch.object(client, "com", change_after_first):
                result = self._run(client)
                self.assertEqual(client.deleted, ["f01+++"])
                self.assertIn("1.txt+++", [item.name for item in client.layers])
                self.assertIn("人工核对", result.message)
                if mode in ("signal", "side"):
                    self.assertIn("1.txt+++", result.message)
                else:
                    self.assertFalse(result.ok)
