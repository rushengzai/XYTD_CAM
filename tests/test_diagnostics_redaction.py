"""诊断包脱敏回归。所有字段均为虚构样本，不连接 Genesis。"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from xytd_cam.core import diagnostics


class DiagnosticRedactionTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"USERNAME": "demo_operator"})
        env.start()
        self.addCleanup(env.stop)

    def test_complete_values_and_adjacent_readable_diagnostics(self):
        for field in (
            "token=FAKEVAL01",
            "password=FAKEVAL02!SENTINEL02",
            "token=FAKEVAL03/SENTINEL03",
            "密码=合成中文值",
            "api_key='FAKEVAL05'",
            'password="FAKEVAL06 SENTINEL06"',
            'API-Key = "含 空格、逗号,分号;与斜杠/的值"',
            '“口令”：‘模拟 值’',
            r'--PASSWORD "value \"quoted\" tail"',
            r'/token:sample\ value/尾部',
            "--token sample==",
            r'\"token\":\"模拟 escaped\"',
            "--用户名 示例人员",
            "--job='合成 料号'",
        ):
            with self.subTest(field=field):
                result = diagnostics._redacted({"message": f"校验 {field} status=10004"})["message"]
                prefix = "--" if field.startswith("--") else "/" if field.startswith("/") else ""
                self.assertEqual(result, f"校验 {prefix}[隐藏] status=10004")

    def test_truncated_quotes_multiple_options_and_non_secret_words(self):
        source = 'tool token=A!B 密码：“合成 例” /apiKey:X/Y password="truncated 尾部\nlayer=f01'
        masked = diagnostics._redacted({"message": source})["message"]
        self.assertEqual(masked, "tool [隐藏] [隐藏] /[隐藏] [隐藏]\nlayer=f01")
        plain = "open_job status=0 job_name=top tokenizer=ok token_count=1 密码错误 工单未打开"
        self.assertEqual(diagnostics._redacted({"message": plain})["message"], plain)

    def test_export_masks_text_and_nested_fields_without_changing_local_record(self):
        raw = "预检失败 password=FAKE!TAIL_A，token=FAKE/TAIL_B，密码=合成值，step=edit"
        report = dict(
            id="XY-TEST", repeats=1, tool="合成检测", title="执行错误", time="2026-12-27T12:00:00",
            message=raw, version="test", category="执行错误", exception="ValueError", code="invalid",
            result="未执行", context={"job": "demo_board", "step": "edit", "work_layer": "f01"},
            calls=[{"action": "run", "parameters": {"job": "demo_board", "layer": "f01"},
                    "request": "123_abcdefab", "gateway_path": "HIDDEN_GATEWAY"}],
            recent=[], snapshot={"nested": [{"access_token": "TAIL_C"}]}, environment={"note": raw},
            stack=["ValueError: " + raw], commands=['check --token "FAKE TAIL_D" status=10004'],
            events=["demo_board demo_operator " + raw],
            genesis_log={"lines": [raw], "error_highlights": [raw]},
        )
        original = json.dumps(report)
        with tempfile.TemporaryDirectory(dir=".") as directory:
            path = Path(directory) / "demo.zip"
            diagnostics.export_report(report, path)
            with ZipFile(path) as archive:
                self.assertIsNone(archive.testzip())
                self.assertEqual(len(archive.infolist()), 8)
                bundle = {name: archive.read(name).decode("utf-8") for name in archive.namelist()}
        self.assertEqual(json.dumps(report), original)
        for marker in ("FAKE", "TAIL_", "合成值", "demo_operator", "demo_board", "HIDDEN_GATEWAY"):
            self.assertNotIn(marker, "\n".join(bundle.values()))
        self.assertIn("step=edit", bundle["故障摘要.txt"])
        self.assertIn("123_abcdefab", bundle["操作记录.json"])
        self.assertIn("status=10004", bundle["Genesis通信.log"])
        self.assertEqual(json.loads(bundle["现场快照.json"])["nested"][0]["access_token"], "[隐藏]")
        self.assertNotIn("TAIL_", diagnostics.detail_summary(report).split("【诊断关键摘录】")[1])
