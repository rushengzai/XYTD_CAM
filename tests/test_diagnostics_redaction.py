"""诊断包脱敏回归。所有字段均为虚构样本，不连接 Genesis。"""

import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from xytd_cam.core import diagnostics
from xytd_cam.core.diagnostic_trace import format_command_brief
from tests.temp_paths import temp_dir


class RegistrationBriefTests(unittest.TestCase):
    def test_only_register_accepts_origins_and_offsets(self):
        fields = "xorigin=0,yorigin=2.5,xoff=-0.025,yoff=+0.01,xscale_o=0,yscale_o=0"
        self.assertEqual(format_command_brief("ncd_register", "ncd_register," + fields), f"[{fields}]")
        self.assertEqual(format_command_brief("other", "other," + fields), "")
        self.assertEqual(format_command_brief("ncd_register", "other," + fields), "")
        common = "angle=0,mirror=no,stage=1,split=1,version=1,type=drill,number=1,mode=all"
        self.assertEqual(format_command_brief("other", f"other,{common},units=mm"), f"[{common}]")
        self.assertEqual(format_command_brief("ncset_units", "ncset_units,units=mm"), "[units=mm]")

    def test_rejects_ambiguous_fields_without_echoing_free_text(self):
        for invalid in (
            "xscale=1.01001,XSCALE=0.98999", "xoff=3, xoff =abc", "yoff=abc,yoff=2",
            "xorigin=private.token", "yorigin=D:/private/file", "xscale_o=..", "yscale_o=1e6",
            "angle=45", "mirror=true", "version=2", "version=1.0", "units=mm", "units=private",
            "machine=private", "job=private", "xscale=0", "xscale=-1", "xscale=1.020031",
            "xscale=nan", "xscale=inf", "yoff=１２３", "xorigin=1234567890123456789",
        ):
            with self.subTest(invalid=invalid):
                brief = format_command_brief("ncd_register", "ncd_register,yscale=1.0000," + invalid)
                self.assertEqual(brief, "[yscale=1.0000]")

    def test_quoted_or_multiline_input_cannot_inject_registration_fields(self):
        for bad in ('job="a,xoff=5,b"', "job='a,yorigin=2,b'", "xoff=0\n,mirror=no"):
            with self.subTest(bad=bad):
                self.assertEqual(format_command_brief("ncd_register", "ncd_register," + bad), "")

    def test_registration_leaves_room_for_status_and_time_in_runner_details(self):
        fields = ("xscale=9999.99999,yscale=9999.99999,xorigin=-9999.99999,yorigin=-9999.99999,"
                  "xoff=-9999.99999,yoff=-9999.99999,xscale_o=-9999.99999,yscale_o=-9999.99999,"
                  "version=1,mirror=yes,angle=270")
        brief = format_command_brief("ncd_register", "ncd_register," + fields)
        self.assertEqual(brief, f"[{fields}]")
        self.assertLessEqual(len(f"COM ncd_register{brief} status=-1234567890 999999.99ms"), 240)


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

    def _export_drl(self, message, **overrides):
        report = dict(
            id="XY-TEST", repeats=1, tool="导出钻带", title="导出失败", time="2026-12-28T09:00:00",
            message=message, version="test", category="执行错误", exception="", code="", result="未交付",
            context={}, calls=[], environment={}, stack=[], commands=[], events=[], recent=[],
        )
        report.update(overrides)
        original = json.dumps(report)
        with temp_dir() as root:
            path = Path(root) / "synthetic.zip"
            diagnostics.export_report(report, path)
            with ZipFile(path) as archive:
                self.assertEqual(len(archive.infolist()), 8)
                files = {name: archive.read(name).decode("utf-8") for name in archive.namelist()}
        self.assertEqual(json.dumps(report), original)
        self.assertIn(message, diagnostics.summary(report))
        return files

    def test_graded_drl_export_keeps_review_id_and_declared_extracts_only(self):
        key = "20261228-091234-abcdef123456"
        message = ("【确认异常】T01 孔位、槽方向、端点或加工次数不符。请核对 ((1234, 7890), None) µm。\n"
                   "图层 f01，钻径 399.12 µm，X=4567 Y=8765，FEATURES 第 17 行。\n"
                   "删除重孔可能已修改工单，未回滚，请先核对现场，不要重复执行。\n复核编号 " + key)
        files = self._export_drl(
            message, commands=["COM ncd_register[angle=90] status=0 1ms"],
            events=["Runner 123_abcd1234 ERROR xytd_cam.modules.output_drl:451 run | " + message[:80],
                    "Runner 123_abcd1234 ERROR xytd_cam.modules.drl.service:1 run | SENSITIVE",
                    "Runner 123_abcd1234 ERROR xytd_cam.core.drl_verify:447 verify_drl | 钻带差集 SENSITIVE",
                    "Runner 123_abcd1234 ERROR xytd_cam.core.drl_review:1 review | SENSITIVE",
                    "Runner 123_abcd1234 ERROR xytd_cam.modules.drl.verify:1 verify_drl | SENSITIVE",
                    "Runner 123_abcd1234 ERROR xytd_cam.modules.drl.review:1 review | SENSITIVE",
                    "Runner 123_abcd1234 钻带异常图元见日志末尾"],
            drl_feature=["f01_ FEATURES 第 4 行", "mm=#P 1 2 r300 P 1 0 N", "inch=#P .1 .2 r11.811 P 1 0 N"],
            drl_nc_table=["f01_ NC 刀表", "set ncrepSIZE=(300)"],
        )
        for value in ("【确认异常】", "孔位", "槽", "核对", "未回滚", "复核编号 " + key, "图元", "NC 刀表"):
            self.assertIn(value, files["故障摘要.txt"])
        for raw in ("7890", "4567", "8765", "399.12", "SENSITIVE"):
            self.assertNotIn(raw, "\n".join(files.values()))
        self.assertIn("mm=#P 1 2 r300", files["应用日志.log"])
        self.assertIn("set ncrepSIZE=(300)", files["应用日志.log"])
        self.assertEqual(files["应用日志.log"].count("Runner 123_abcd1234 钻带核验事件明细已省略"), 1)
        self.assertIn("ncd_register[angle=90] status=0", files["Genesis通信.log"])

    def test_graded_drl_from_rpc_preserves_registration_advice_without_offsets(self):
        message = ("【待人工复核】预检未通过（未执行删除重孔）。定位基准相差 X=-80.08 Y=-100.15 µm。"
                   "\n复核编号 20261228-091234-abcdef123456\n复核编号 20261228-091234-abcdef123457")
        source = dict(tool="工作台", calls=[{"tool": "output_drl", "action": "run"}])
        text = self._export_drl(message, **source)["故障摘要.txt"]
        self.assertIn("不要平移补偿", text)
        self.assertIn("未执行删除重孔", text)
        for sensitive in ("80.08", "100.15", "复核编号"):
            self.assertNotIn(sensitive, text)

    def test_review_failure_without_id_does_not_expose_detail_or_fabricate_reference(self):
        message = ("【待人工复核】导出前预检未通过。FEATURES 极性或刀号无效。X=1.23456 mm，Y=2.34567 mm。\n"
                   "隔离记录保存失败，请保留现场并核对磁盘与目录权限。PRIVATE")
        files = self._export_drl(message, events=[message])
        text = "\n".join(files.values())
        for raw in ("PRIVATE", "1.23456", "2.34567", "复核编号", "见日志末尾"):
            self.assertNotIn(raw, text)
        for label in ("【待人工复核】", "预检", "极性", "保存失败", "权限"):
            self.assertIn(label, files["故障摘要.txt"])
        self.assertIn(message, self._export_drl(message, tool="其他工具")["故障摘要.txt"])
        self.assertIn("原记录", self._export_drl("原记录")["故障摘要.txt"])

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
        with temp_dir() as directory:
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
