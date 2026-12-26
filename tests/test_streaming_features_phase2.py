"""Phase 2：整层 FEATURES 流式读取、轻量摘要与 publish 回读收敛专项测试。"""

from __future__ import annotations

import io
import logging
import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

from xytd_cam.core import genesis_client, genesis_transport
from xytd_cam.core.genesis_client import GenesisClient, info_lines
from xytd_cam.modules.char_edit import CharEditService
from xytd_cam.modules.copper_writeback import CopperLayer, remaining_snapshot, surface_snapshot
from xytd_cam.modules.makedwg import MakeDwgService
from xytd_cam.modules.makedwg_publish import (
    DrawingPublisher,
    LayerFingerprint,
    _scan_features,
    canvas_digest,
    drawing_digest,
)
from xytd_cam.modules.origin_snapshots import (
    LayerSnapshot,
    layer_digest_from_lines,
    layer_snapshot,
    layer_snapshot_from_lines,
    snapshot_digest,
    snapshot_digest_chain,
)
from xytd_cam.ui.contracts import CharEditRequest, MakeDwgRequest

if __package__:
    from .char_edit_fake import _SimGenesisClient
    from .copper_fakes import CopperGenesisFake
    from .drawing_fake import FakeGenesis
else:
    from char_edit_fake import _SimGenesisClient
    from copper_fakes import CopperGenesisFake
    from drawing_fake import FakeGenesis


class _StreamingDrawingFake(FakeGenesis):
    """原生实现 iter_info_lines 的流式替身：用于验证发布路径不退化为整块 do_info_text。"""

    def __init__(self):
        super().__init__()
        self.stream_reads: list[str] = []

    @contextmanager
    def iter_info_lines(self, args, units="mm"):
        self.stream_reads.append(args)
        _, _, _, entity, _, field = args.split()
        layer = entity.split("/")[-1]
        assert field == "FEATURES" and units == "mm" and layer in self.special_layers

        def _gen():
            yield f"### Layer - {layer} features data ###"
            for item in self.contents.get(layer, ()):
                for line in item.splitlines():
                    yield line

        yield _gen()

    def do_info_text(self, args, units="mm"):
        raise AssertionError(f"流式路径不应调用 do_info_text：{args}")


class _StreamingCopperFake(CopperGenesisFake):
    """原生实现 iter_info_lines 的铜皮流式替身。"""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.stream_reads: list[str] = []

    @contextmanager
    def iter_info_lines(self, args, units="mm"):
        self.stream_reads.append(args)
        text = super().do_info_text(args, units=units)
        yield (line for line in text.splitlines())

    def do_info_text(self, args, units="mm"):
        raise AssertionError(f"铜皮流式摘要不应调用 do_info_text：{args}")


class _StreamingCharEditFake(_SimGenesisClient):
    """为 iter_info_lines 计数以验证 char_edit 的流式读取与回读比对。"""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.stream_reads: list[str] = []

    @contextmanager
    def iter_info_lines(self, args, units="mm"):
        self.stream_reads.append(args)
        text = super().do_info_text(args, units=units)
        yield (line for line in text.splitlines())


class IterInfoLinesTests(unittest.TestCase):
    def _make_writer_client(self, tmp_dir: str, payload: bytes):
        transport = Mock()
        info_path = Path(tmp_dir) / "share" / "tmp" / f"info_csh.{os.getpid()}"

        def fake_send(line: str):
            if "COM info," in line:
                info_path.parent.mkdir(parents=True, exist_ok=True)
                info_path.write_bytes(payload)

        transport.send_line.side_effect = fake_send
        transport.recv_line.side_effect = ["0", ""]
        return GenesisClient(transport), info_path

    def test_utf8_sig_bom_stripped_and_temp_file_cleaned(self):
        payload = b"\xef\xbb\xbf### Layer - gtl features data ###\r\n#1 #L 0 0 1 0 r10 P 0 ;.note=\xe4\xb8\xad\xe6\x96\x87\n"
        with tempfile.TemporaryDirectory(dir=".") as tmp, patch.dict(os.environ, {"GENESIS_DIR": tmp}):
            client, info_path = self._make_writer_client(tmp, payload)
            with self.assertLogs("xytd_cam.core.genesis_client", "DEBUG") as logs:
                with client.iter_info_lines("-t layer -e j/s/gtl -d FEATURES") as lines:
                    self.assertTrue(info_path.exists())
                    collected = list(lines)
            self.assertEqual(collected, [
                "### Layer - gtl features data ###",
                "#1 #L 0 0 1 0 r10 P 0 ;.note=中文",
            ])
            self.assertFalse(info_path.exists())
            self.assertEqual(logs.records[0].levelno, logging.DEBUG)
            self.assertIn("status=0", logs.records[0].getMessage())

    def test_encoding_fallback_for_gbk_on_first_and_later_lines(self):
        for name, raw_lines in (
            ("first_line_gbk", ["中文首行", "#L 0 0 1 0 r10 P 0"]),
            ("ascii_then_gbk", ["### Layer - gtl features data ###", "#L 0 0 1 0 r10 P 0 ;.txt=字符回退"]),
        ):
            with self.subTest(name=name), tempfile.TemporaryDirectory(dir=".") as tmp, \
                    patch.dict(os.environ, {"GENESIS_DIR": tmp}), \
                    patch.object(genesis_client, "ENCODING", "gbk"), \
                    patch.object(genesis_transport, "ENCODING", "gbk"):
                payload = ("\r\n".join(raw_lines) + "\r\n").encode("gbk")
                client, info_path = self._make_writer_client(tmp, payload)
                with client.iter_info_lines("-t layer -e j/s/gtl -d FEATURES") as lines:
                    self.assertEqual(list(lines), raw_lines)
                self.assertFalse(info_path.exists())

    @patch.object(genesis_client, "ENCODING", "gbk")
    @patch.object(genesis_transport, "ENCODING", "gbk")
    def test_stream_matches_whole_file_before_first_ambiguous_attribute(self):
        text = ("### Layer - a features data ###\r\n"
                "#L 0 0 1 0 r10 P 0 ;.txt=图\r\n"
                "#L 0 0 1 1 r10 P 0 ;.txt=中文\r\n")
        for encoding in ("gbk", "utf-8", "utf-8-sig", "ascii"):
            source = text.replace("图", "a").replace("中文", "b") if encoding == "ascii" else text
            with self.subTest(encoding=encoding), tempfile.TemporaryDirectory(dir=".") as tmp, \
                    patch.dict(os.environ, {"GENESIS_DIR": tmp}):
                client, path = self._make_writer_client(tmp, source.encode(encoding))
                with client.iter_info_lines("-t layer -e j/s/a -d FEATURES") as lines:
                    expected = genesis_transport._read_genesis_text(path).splitlines()
                    actual = list(lines)
                client._transport.send_line.assert_called_once()
                self.assertFalse(path.exists())
                self.assertEqual(expected, source.splitlines())
                self.assertEqual(_scan_features(actual, "a"), _scan_features(expected, "a"))
                self.assertEqual(layer_digest_from_lines(actual, "a"), layer_digest_from_lines(expected, "a"))
                self.assertEqual(actual, expected)

    @patch.object(genesis_client, "ENCODING", "gbk")
    @patch.object(genesis_transport, "ENCODING", "gbk")
    def test_early_exit_still_uses_encoding_decided_by_later_blocks(self):
        data = "图\n".encode("gbk") + b"x\n" * 65536 + "中文".encode("gbk")
        with io.BytesIO(data) as stream, patch.object(stream, "read", wraps=stream.read) as read:
            lines = genesis_client._iter_binary_lines(stream)
            self.assertEqual(next(lines), "图")
            lines.close()
            self.assertFalse(stream.closed)
            self.assertGreater(read.call_count, 1)
            for call in read.call_args_list:
                self.assertGreater(call.args[0], 0)
                self.assertLess(call.args[0], len(data))

    @patch.object(genesis_client, "ENCODING", "gbk")
    @patch.object(genesis_transport, "ENCODING", "gbk")
    def test_multibyte_across_block_and_truncated_utf8_without_final_newline(self):
        for name, payload in (
            ("split_utf8", b"x" * (65536 - 1) + "中文".encode()),
            ("truncated_utf8_valid_gbk", "图\r\n".encode("gbk") + b"\xe4\xb8"),
            ("partial_bom_valid_gbk", b"\xef\xbb"),
            ("bom_only", b"\xef\xbb\xbf"),
            ("embedded_bom", "a\n\ufeffb".encode("utf-8-sig")),
        ):
            with self.subTest(name=name), tempfile.TemporaryDirectory(dir=".") as tmp, \
                    patch.dict(os.environ, {"GENESIS_DIR": tmp}):
                client, path = self._make_writer_client(tmp, payload)
                with client.iter_info_lines("-d FEATURES") as lines:
                    self.assertEqual(list(lines), genesis_transport._read_genesis_text(path).splitlines())
                self.assertFalse(path.exists())

    @patch.object(genesis_client, "ENCODING", "gbk")
    @patch.object(genesis_transport, "ENCODING", "gbk")
    def test_truncated_in_both_encodings_raises_and_cleans_file(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp, patch.dict(os.environ, {"GENESIS_DIR": tmp}):
            client, path = self._make_writer_client(tmp, b"header\n\xe4")
            with client.iter_info_lines("-d FEATURES") as lines:
                with self.assertRaises(UnicodeDecodeError):
                    genesis_transport._read_genesis_text(path)
                with self.assertRaises(UnicodeDecodeError):
                    list(lines)
            self.assertFalse(path.exists())

    def test_exception_and_early_break_close_handle_and_delete_temp_file(self):
        payload = b"line1\nline2\nline3\n"
        with tempfile.TemporaryDirectory(dir=".") as tmp, patch.dict(os.environ, {"GENESIS_DIR": tmp}):
            client, info_path = self._make_writer_client(tmp, payload)
            with self.assertRaisesRegex(ValueError, "stop early"):
                with client.iter_info_lines("-t layer -e j/s/gtl -d FEATURES") as lines:
                    self.assertEqual(next(lines), "line1")
                    raise ValueError("stop early")
            self.assertFalse(info_path.exists())

            client2, info_path2 = self._make_writer_client(tmp, payload)
            with client2.iter_info_lines("-t layer -e j/s/gtl -d FEATURES") as lines:
                for item in lines:
                    self.assertEqual(item, "line1")
                    break
            self.assertFalse(info_path2.exists())

    def test_nonzero_status_preserves_original_error_when_unlink_fails(self):
        transport = Mock()
        transport.recv_line.side_effect = ["19", "layer missing"]
        client = GenesisClient(transport)
        path = Mock(spec=Path)
        path.as_posix.return_value = "info.tmp"
        path.unlink.side_effect = PermissionError("busy")
        with patch("xytd_cam.core.genesis_client._temp_path", return_value=path), \
                self.assertLogs("xytd_cam.core.genesis_client", "WARNING"), \
                self.assertRaisesRegex(RuntimeError, "info.*19.*layer missing"):
            with client.iter_info_lines("-t layer -e j/s/bad -d FEATURES"):
                pass
        path.unlink.assert_called_once_with(missing_ok=True)

    def test_info_lines_fallback_for_duck_type_and_monkeypatched_clients(self):
        class _DuckClient:
            def do_info_text(self, args, units="mm"):
                return f"H:{args}:{units}\n#L 0 0 1 0 r10 P 0"

        with info_lines(_DuckClient(), "-t layer -e j/s/a -d FEATURES") as lines:
            self.assertEqual(list(lines), ["H:-t layer -e j/s/a -d FEATURES:mm", "#L 0 0 1 0 r10 P 0"])

        patched = GenesisClient(Mock())
        patched.do_info_text = lambda args, units="mm": "row1\nrow2"
        with info_lines(patched, "-d FEATURES") as lines:
            self.assertEqual(list(lines), ["row1", "row2"])


class DrawingPublisherStreamingTests(unittest.TestCase):
    def setUp(self):
        self.cam = _StreamingDrawingFake()
        self.service = MakeDwgService(self.cam, "JobX", "edit", 42)
        self.publisher = DrawingPublisher(self.cam, live=False)
        self.req = MakeDwgRequest("JobX", "edit", ("a",), False)

    def test_streaming_fingerprint_matches_legacy_digest_and_rejects_corrupt_features(self):
        rows = (
            "#S P 0",
            "#OB 0 0 I",
            "#OS 10 0",
            "#OS 10 10",
            "#OS 0 10",
            "#OE",
            "#SE",
            "#L 0 0 20 0 r10 P 0",
        )
        self.cam.special_layers.add("edit-dwg")
        self.cam.contents["edit-dwg"] = ["\n".join(rows[:7]), rows[7]]
        fp = self.publisher.features(self.req, "edit-dwg")
        self.assertIsInstance(fp, LayerFingerprint)
        self.assertEqual(fp.count, 2)
        self.assertEqual(
            drawing_digest("JobX", "edit", "edit-dwg", fp),
            drawing_digest("JobX", "edit", "edit-dwg", rows),
        )
        self.assertEqual(
            canvas_digest("JobX", "edit", (("edit-dwg", fp),)),
            canvas_digest("JobX", "edit", (("edit-dwg", rows),)),
        )

        # 图元篡改与行序异常：摘要必然不同
        self.cam.special_layers.add("other-dwg")
        self.cam.contents["other-dwg"] = [rows[7], "\n".join(rows[:7])]
        self.assertNotEqual(self.publisher.features(self.req, "other-dwg"), fp)

        # 面未闭合 / 非法坐标 / 标题不符 / FEAT_HIST 不符均准确拦截
        for bad in (
            ["#S P 0\n#OB 0 0 I\n#OS 1 0\n#OS 1 1"],
            ["#S P 0\n#OB 0 0 I\n#OS 1 0\n#OE"],
            ["#L nan 0 1 0 r10 P 0"],
        ):
            with self.subTest(bad=bad):
                self.cam.contents["other-dwg"] = bad
                with self.assertRaises(RuntimeError):
                    self.publisher.features(self.req, "other-dwg")

        # FEAT_HIST 计数篡改拦截
        self.cam.contents["other-dwg"] = [rows[7]]
        orig_info = self.cam.do_info
        with patch.object(self.cam, "do_info",
                          side_effect=lambda a, units="mm": {"gFEAT_HISTtotal": "9"} if "FEAT_HIST" in a else orig_info(a, units)):
            with self.assertRaisesRegex(RuntimeError, "数量无法核实"):
                self.publisher.features(self.req, "other-dwg")

    def test_smt_publish_bounds_reads_and_protects_last_process_layer(self):
        sources = ("gw-gtp", "gw-gto")
        silk, paste = "edit-smt-silk", "edit-smt-paste"
        self.cam.set_layers(sources)
        self.cam.contents.update({"gw-gtp": ["#P 3 2 r50 P 0 0 N"], "gw-gto": ["#P 1 2 r50 P 0 0 N"]})
        self.cam.special_layers.update((silk, paste))
        for name in (silk, paste):
            self.cam.contents[name] = ["#P 1 1 r200 P 0 0 N"]
        service = MakeDwgService(self.cam, "JobX", "edit", 42, frame_variant="smt")
        request = MakeDwgRequest("JobX", "edit", sources, False, frame_variant="smt")
        result = service.run(request)
        self.assertTrue(result.ok, result.message)
        for name in (silk, paste):
            self.assertEqual(sum(f"/edit/{name} " in args for args in self.cam.stream_reads), 3)

        old_silk = self.cam.contents[silk].copy()
        self.cam.contents["gw-gto"] = ["#P 5 2 r50 P 0 0 N"]
        moved = "#P 9 2 r50 P 0 0 N"
        send = self.cam.com

        def adjust(command, **params):
            reply = send(command, **params)
            if command == "sel_copy_other" and params["target_layer"] == silk:
                self.cam.contents[paste][0] = moved
            return reply

        with patch.object(self.cam, "com", side_effect=adjust):
            result = service.run(request)
        self.assertFalse(result.ok)
        self.assertIn("edit-smt-paste 备份后出现微调", result.message)
        self.assertEqual(self.cam.contents[silk], old_silk)
        self.assertEqual(self.cam.contents[paste][0], moved)

    def test_publish_readback_converged_to_at_most_3_per_layer_and_rolls_back_on_error(self):
        # 1) 首次生成：对目标层 edit-dwg 仅回读 1 次（<= 3）
        res_first = self.service.run(MakeDwgRequest("JobX", "edit", ("a",), False))
        self.assertTrue(res_first.ok, res_first.message)
        first_target_reads = [a for a in self.cam.stream_reads if "/edit/edit-dwg " in a]
        self.assertEqual(len(first_target_reads), 1)

        # 2) 重建已有层：对同层 edit-dwg 整层回读 <= 3 次（生成前 1 + 清空前 1 + 写入终检 1）
        self.cam.stream_reads.clear()
        res_rebuild = self.service.run(MakeDwgRequest("JobX", "edit", ("a",), False))
        self.assertTrue(res_rebuild.ok, res_rebuild.message)
        rebuild_target_reads = [a for a in self.cam.stream_reads if "/edit/edit-dwg " in a]
        self.assertLessEqual(len(rebuild_target_reads), 3)
        self.assertEqual(len(rebuild_target_reads), 3)

        # 3) 写入后发生篡改导致终检失败：触发完整逆序恢复，原图无损
        original = list(self.cam.contents["edit-dwg"])
        send = self.cam.com

        def tamper_on_copy(command, **params):
            reply = send(command, **params)
            if command == "sel_copy_other" and params.get("target_layer") == "edit-dwg":
                self.cam.contents["edit-dwg"].append("#P 9 9 r10 P 0 0 N")
            return reply

        with patch.object(self.cam, "com", side_effect=tamper_on_copy):
            res_fail = self.service.run(MakeDwgRequest("JobX", "edit", ("a",), False))
        self.assertFalse(res_fail.ok)
        self.assertIn("已变化", res_fail.message)
        # 因写入后的内容被外部注入了额外图元，回滚检测为非本次写入并安全保留备份层
        backups = [name for name in self.cam.special_layers if name.startswith("xytd_old0_")]
        self.assertEqual(len(backups), 1)
        self.assertEqual(self.cam.contents[backups[0]], original)


class OriginCopperCharEditStreamingTests(unittest.TestCase):
    def test_origin_layer_digest_polarity_runs_multiplicity_and_errors(self):
        base = [
            "### Layer - gtl features data ###",
            "#L 0 0 1 0 r10 P 0",
            "#P 2 2 r20 P 0 0 N",
            "#L 3 3 4 3 r10 N 0",
            "#L 5 5 6 5 r10 P 0",
        ]
        reordered_same_run = [base[0], base[2], base[1], base[3], base[4]]
        crossed_polarity = [base[0], base[1], base[4], base[2], base[3]]
        duplicated = [base[0], base[1], base[1], base[2], base[3], base[4]]

        d_base = layer_digest_from_lines(base, "JobX/edit/gtl")
        snap_base = layer_snapshot_from_lines(base, "JobX/edit/gtl")
        self.assertEqual(d_base, snapshot_digest(snap_base))
        self.assertEqual(layer_digest_from_lines(reordered_same_run, "JobX/edit/gtl"), d_base)
        self.assertNotEqual(layer_digest_from_lines(crossed_polarity, "JobX/edit/gtl"), d_base)
        self.assertNotEqual(layer_digest_from_lines(duplicated, "JobX/edit/gtl"), d_base)

        # 极性不明图元严守顺序
        unknown_pol_a = ["#T 0 0 font ? 0 N 1 1 1 'A'", "#T 1 0 font ? 0 N 1 1 1 'B'"]
        unknown_pol_b = list(reversed(unknown_pol_a))
        self.assertNotEqual(
            layer_digest_from_lines(unknown_pol_a, "gtl"),
            layer_digest_from_lines(unknown_pol_b, "gtl"),
        )

        # 拼接链摘要与全量拼接快照摘要一致
        s1 = layer_snapshot("\n".join(base[:3]), "gtl")
        s2 = layer_snapshot("\n".join(base[3:]), "gtl")
        self.assertEqual(snapshot_digest_chain(s1, s2), d_base)

        # 残缺面与未知记录拦截
        for invalid in (["#S P 0"], ["### Layer - wrong features data ###", "#L 0 0 1 0 r10 P 0"]):
            with self.subTest(invalid=invalid):
                with self.assertRaises(RuntimeError):
                    layer_digest_from_lines(invalid, "JobX/edit/gtl")

    def test_copper_writeback_streaming_digest_accepts_reorder_and_blocks_tamper(self):
        client = _StreamingCopperFake(units="mm")
        layer = CopperLayer(client, "JobX", "edit", "gtl", "smooth_copper", [], [])
        original = layer._snapshot("gtl")
        self.assertTrue(client.stream_reads)

        # 1) 同极性段内换序允许通过
        client.features["gtl"].reverse()
        layer._check_source(original)

        # 2) 原层被篡改立即拦截
        client.features["gtl"].append({"type": "pad", "symbol": "r200", "selected": False, "tag": "intruder"})
        with self.assertRaisesRegex(RuntimeError, "原层 gtl 图元已变化"):
            layer._check_source(original)
        client.features["gtl"].pop()

        # 3) _verify_result 流式拼接比对：一致放行，篡改拦截
        selected = surface_snapshot(original)
        retained = remaining_snapshot(original, selected)
        layer._verify_result(retained, selected, failure="写回不一致")
        client.features["gtl"][0]["symbol"] = "r999"
        with self.assertRaisesRegex(RuntimeError, "写回不一致"):
            layer._verify_result(retained, selected, failure="写回不一致")

    def test_char_edit_streaming_digest_success_and_tamper_detection(self):
        client = _StreamingCharEditFake()
        service = CharEditService(client, "job1", "edit")
        req = CharEditRequest("job1", "edit", "gto", height=0.8, dot_diameter=0.12, spacing=0.25, direction="X")
        ok_res = service.run(req)
        self.assertTrue(ok_res.ok, ok_res.message)
        self.assertTrue(client.stream_reads)

        # 篡改原字备份 orig 时必须拦截并中止删旧
        tamper_client = _StreamingCharEditFake()
        tamper_service = CharEditService(tamper_client, "job1", "edit")
        orig_com = tamper_client.com

        def tamper_backup(command, **params):
            reply = orig_com(command, **params)
            if command == "sel_change_sym" and params.get("symbol") == "r120":
                for name, feats in tamper_client.layers.items():
                    if name not in ("gto", "gbo", "gko") and any(f.kind == "T" for f in feats):
                        feats.clear()
            return reply

        with patch.object(tamper_client, "com", side_effect=tamper_backup):
            bad_res = tamper_service.run(req)
        self.assertFalse(bad_res.ok)
        self.assertIn("原字备份", bad_res.message)

        # 删旧前篡改工作层 work 时必须拦截并中止删旧
        work_client = _StreamingCharEditFake()
        work_service = CharEditService(work_client, "job1", "edit")
        work_com = work_client.com

        def tamper_work(command, **params):
            reply = work_com(command, **params)
            if command == "sel_ref_feat":
                work_client.layers["gto"].append(work_client.layers["gto"][0])
            return reply

        with patch.object(work_client, "com", side_effect=tamper_work):
            work_res = work_service.run(req)
        self.assertFalse(work_res.ok)
        self.assertIn("不一致", work_res.message)


if __name__ == "__main__":
    unittest.main()
