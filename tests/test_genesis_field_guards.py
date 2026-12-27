"""原生图元编码与跨页单位保护的最小回归。"""

import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from xytd_cam.core import genesis_client, genesis_transport


class NativeFeatureTextTests(unittest.TestCase):
    def _read_both(self, data, native, expected, *, pipe_features=False):
        with patch.object(genesis_client, "ENCODING", native), \
                patch.object(genesis_transport, "ENCODING", native), \
                tempfile.TemporaryDirectory(dir=".") as folder:
            path = Path(folder, "FEATURES")
            path.write_bytes(data)
            self.assertEqual(genesis_transport._read_genesis_text(path, pipe_features=pipe_features), expected)
            with io.BytesIO(data) as stream:
                lines = genesis_client._iter_binary_lines(stream, pipe_features=pipe_features)
                self.assertEqual(list(lines), expected.splitlines())
                self.assertFalse(stream.closed)

    def test_native_cp936_header_with_one_ambiguous_character(self):
        title = "### Layer - gbo features data ###\n"
        for row in ("#T 3 4 simple P 0 N 1.1 1.5 1.00000 '图' 1;.nomenclature",
                    "#L 0 0 1 0 r10 P 0 ;.txt=图"):
            for before in ("", " " * (65535 - len(title) - row.index("图"))):
                text = title + before + row + "\n"
                data = text.encode("cp936")
                self.assertNotEqual(data.decode("utf-8"), text)
                self._read_both(data, "cp936", text, pipe_features=True)
                self._read_both(data, "cp936", data.decode("utf-8"))

    def test_pipe_only_for_feature_info_and_not_similar_names(self):
        pipe = genesis_client.GenesisClient(genesis_transport.PipeTransport())
        other = genesis_client.GenesisClient(Mock())
        self.addCleanup(pipe.close)
        self.addCleanup(other.close)
        for desc in ("-d FEATURES -o select", "-t layer -e job/step/l -d FEATURES"):
            self.assertTrue(pipe._pipe_features(desc))
            self.assertFalse(other._pipe_features(desc))
        for desc in ("-d FEAT_HIST", "-d FEATURES_SUM", "-t layer -e job/edit/features"):
            self.assertFalse(pipe._pipe_features(desc))

    def test_ordinary_utf8_with_an_identical_layer_header(self):
        for name in ("Café", "Müller", "Ω", "±", "25°C", "µm", "слой"):
            text = f"### Layer - gto features data ###\n#T 3 4 simple P 0 N 1.1 1.5 1 '{name}' 1\n"
            self._read_both(text.encode(), "gbk", text)
            self._read_both(text.encode("utf-8-sig"), "gbk", text, pipe_features=True)

    def test_invalid_layer_headers_cannot_change_the_preferred_encoding(self):
        for title in ("### Layer -  features data ###", "### Layer - gto features data ### x"):
            text = title + "\r\n#L 0 0 1 0 r10 P 0 ;.txt=±\r\n"
            self._read_both(text.encode(), "cp936", text, pipe_features=True)

    def test_bom_utf8_evidence_and_non_native_input_remain_utf8(self):
        head = "### Layer - gto features data ###\n"
        first = "#L 0 0 1 0 r10 P 0 ;.txt=\u037c\n"
        for data, codec, expected in (
            ((head + first).encode("utf-8-sig"), "cp936", head + first),
            ((head + first + "中文").encode(), "gbk", head + first + "中文"),
            ((head + first).encode(), "utf-8", head + first),
            (first.encode(), "cp936", first),
        ):
            self._read_both(data, codec, expected)


class WorkingUnitGuardTests(unittest.TestCase):
    def setUp(self):
        self.client = genesis_client.GenesisClient(Mock())
        self.page = "orig"
        self.units = "inch"
        self.writes = []
        self.client.get_units = lambda: self.units
        self.client.checked_com = self._set

    def _set(self, cmd, **params):
        self.assertEqual(cmd, "units")
        self.units = params["type"]
        self.writes.append((self.page, self.units))

    def _guard(self):
        if self.page != "orig":
            raise RuntimeError("Step 已切换")

    def test_switch_during_initial_read_is_not_a_restore_request(self):
        def read():
            self.page = "pnl"
            return "inch"

        self.client.get_units = read
        with self.assertRaisesRegex(RuntimeError, "Step 已切换"):
            with self.client.metric_units(guard=self._guard):
                self.fail("不应进入操作")
        self.assertEqual(self.writes, [])

    def test_restore_only_original_page_and_keep_first_failure(self):
        notes = []
        with self.assertRaisesRegex(ValueError, "原执行失败"):
            with self.client.metric_units(notes, guard=self._guard):
                self.page = "edit"
                raise ValueError("原执行失败")
        self.assertEqual(self.writes, [("orig", "mm")])
        self.assertIn("Step 已切换", notes[0])

    def test_changed_page_at_exit_reports_unconfirmed_restore(self):
        with self.assertRaisesRegex(RuntimeError, "恢复 Genesis 单位 inch 失败"):
            with self.client.working_units("mm", guard=self._guard):
                self.page = "edit"
        self.assertEqual(self.writes, [("orig", "mm")])

    def test_guarded_units_still_restore_on_original_page(self):
        with self.client.metric_units(guard=self._guard):
            self.assertEqual(self.units, "mm")
        self.assertEqual(self.writes, [("orig", "mm"), ("orig", "inch")])

    def test_disconnected_guard_does_not_mask_first_error(self):
        notes = []
        guard = Mock()
        with self.assertRaisesRegex(ValueError, "原执行失败"):
            with self.client.metric_units(notes, guard=guard):
                guard.side_effect = EOFError()
                raise ValueError("原执行失败")
        self.assertEqual(self.writes, [("orig", "mm")])
        self.assertIn("EOFError", notes[0])
