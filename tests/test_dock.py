from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from xytd_cam.core.gateway_client import GatewayClient
from xytd_cam.modules.dock import DockService
from xytd_cam.ui.contracts import DockToolItem, GenesisConnectionStatus
from xytd_cam.ui.tokens import module_version


class DockTests(unittest.TestCase):
    def setUp(self):
        self.gateway = Mock(spec=GatewayClient)
        self.service = DockService(self.gateway)

    def test_all_ten_core_tools_are_enabled(self):
        tools = self.service.list_tools()
        self.assertEqual([tool.tool_id for tool in tools if tool.enabled],
                         ["makedwg", "output_tgz", "output_dxf", "output_gerber", "output_drl",
                          "fengbian_2l", "fengbian_4l", "align_frame", "add_mark_smt", "endhole"])
        self.assertEqual(tools[0].name, "跑单体图")
        self.assertEqual([tool.badge for tool in tools], [module_version(tool.tool_id) for tool in tools])
        tgz = next(tool for tool in tools if tool.tool_id == "output_tgz")
        self.assertEqual((tgz.name, tgz.group), ("输出 TGZ", "出图与输出"))
        self.assertEqual(tgz.keywords, ("tgz", "odb", "export", "输出tgz"))
        dxf = next(tool for tool in tools if tool.tool_id == "output_dxf")
        self.assertEqual((dxf.name, dxf.group), ("DXF 输出", "出图与输出"))
        self.assertEqual(dxf.keywords, ("dxf", "output", "导出dxf", "dxf输出"))
        gerber = next(tool for tool in tools if tool.tool_id == "output_gerber")
        self.assertEqual((gerber.name, gerber.group), ("输出 GBR", "出图与输出"))
        self.assertEqual(gerber.keywords, ("gbr", "gerber", "output", "输出gbr", "菲林"))
        drl = next(tool for tool in tools if tool.tool_id == "output_drl")
        self.assertEqual((drl.name, drl.group), ("钻带输出", "出图与输出"))
        self.assertEqual(drl.keywords, ("drl", "drill", "zd", "excellon", "钻带", "钻带输出"))
        align_frame = next(tool for tool in tools if tool.tool_id == "align_frame")
        self.assertEqual((align_frame.name, align_frame.group), ("模板框对齐", "拼板与封边"))
        self.assertEqual(align_frame.keywords, ("mk", "frame", "moban", "pnl", "模板框", "移动模板框", "对齐模板框", "打散", "pcs"))
        add_mark_smt = next(tool for tool in tools if tool.tool_id == "add_mark_smt")
        self.assertEqual((add_mark_smt.name, add_mark_smt.group, add_mark_smt.badge), ("加 MARK/SMT", "拼板与封边", "V1.2"))
        self.assertEqual(add_mark_smt.keywords, ("mark", "smt", "fiducial", "set", "定位孔", "光学点", "加mark", "加smt"))
        endhole = next(tool for tool in tools if tool.tool_id == "endhole")
        self.assertEqual((endhole.name, endhole.group), ("加尾孔", "钻孔与外形"))
        self.assertEqual(endhole.keywords, ("wk", "weikong", "endhole", "尾孔", "加尾孔"))
        self.assertEqual(endhole.description, "按钻孔刀径自动生成带 .drill_first_last=last 属性的尾孔")
        for tool in tools:
            if tool.tool_id.startswith("fengbian_"):
                self.assertIn("检查必需图层", tool.description)

    def test_rejects_unknown_and_disabled_tools(self):
        planned = DockToolItem("planned", "规划工具", "出图与输出", enabled=False)
        with patch.object(self.service, "list_tools", return_value=(planned,)):
            for tool_id, message in (("missing", "未找到"), ("planned", "尚未启用")):
                result = self.service.launch_tool(tool_id)
                self.assertFalse(result.ok)
                self.assertEqual(result.tool_id, tool_id)
                self.assertIn(message, result.message)
        self.gateway.run_script.assert_not_called()

    @patch.object(DockService, "_find_runner", return_value=None)
    @patch.object(DockService, "_find_makedwg", return_value=None)
    def test_missing_executable(self, find_makedwg, find_runner):
        result = self.service.launch_tool("makedwg")
        self.assertFalse(result.ok)
        self.assertEqual(result.message, "未找到跑单体图程序，请先执行打包。")
        self.gateway.run_script.assert_not_called()

    def test_connection_returns_first_session_or_offline_status(self):
        self.gateway.list_sessions.side_effect = [("1@HOST", "2@HOST"), ()]
        self.assertEqual(self.service.check_connection(), GenesisConnectionStatus(True, "1@HOST", "Genesis 已连接"))
        self.assertEqual(self.service.check_connection(), GenesisConnectionStatus(False, message="未检测到运行中的 Genesis"))

    def test_connection_handles_gateway_errors(self):
        for error in (FileNotFoundError("gateway.exe"), subprocess.TimeoutExpired("WHO", 5), RuntimeError("WHO failed")):
            with self.subTest(error=error):
                self.gateway.list_sessions.side_effect = error
                status = self.service.check_connection()
                self.assertFalse(status.connected)
                self.assertEqual(status.session_id, "")
                self.assertIn(f"Gateway 不可用：{error}", status.message)

    def test_resolves_source_and_frozen_layouts(self):
        with tempfile.TemporaryDirectory(dir=".") as folder:
            root = Path(folder).resolve()
            dist = root / "dist"
            filename = "XYTD_Runner.exe"
            sibling = dist / "XYTD_Runner" / filename
            sibling.parent.mkdir(parents=True)
            sibling.touch()
            with patch("xytd_cam.modules.dock.__file__", str(root / "src/xytd_cam/modules/dock.py")):
                self.assertEqual(self.service._find_runner(), sibling)
            dock_dir = dist / "XYTD_Dock"
            with patch.object(sys, "frozen", True, create=True), patch.object(sys, "executable", str(dock_dir / "XYTD_Dock.exe")):
                self.assertEqual(self.service._find_runner(), sibling)
                sibling.unlink()
                tools_path = dock_dir / "tools/XYTD_Runner" / filename
                tools_path.parent.mkdir(parents=True)
                tools_path.touch()
                self.assertEqual(self.service._find_runner(), tools_path)
                nested = dock_dir / "XYTD_Runner" / filename
                nested.parent.mkdir()
                nested.touch()
                self.assertEqual(self.service._find_runner(), nested)
                bundled = dock_dir / filename
                bundled.touch()
                self.assertEqual(self.service._find_runner(), bundled)

    @patch.object(DockService, "_find_runner", return_value=None)
    @patch.object(DockService, "_find_makedwg", return_value=Path("dist/XYTD_MakeDwg/XYTD_MakeDwg.exe"))
    def test_legacy_makedwg_fallback_uses_gateway_and_surfaces_errors(self, find_makedwg, find_runner):
        self.gateway.run_script.side_effect = [(0, "0"), (13, "invalid"), FileNotFoundError("gateway.exe")]
        self.assertTrue(self.service.launch_tool("makedwg").ok)
        self.gateway.run_script.assert_called_with("dist/XYTD_MakeDwg/XYTD_MakeDwg.exe")
        result = self.service.launch_tool("makedwg")
        self.assertFalse(result.ok)
        self.assertRegex(result.message, "13.*invalid")
        result = self.service.launch_tool("makedwg")
        self.assertFalse(result.ok)
        self.assertIn("gateway.exe", result.message)

    @patch.object(DockService, "_find_makedwg")
    @patch.object(DockService, "_find_runner", return_value=Path("dist/XYTD_Runner/XYTD_Runner.exe"))
    def test_launch_enabled_tools_through_runner_with_tool_param(self, find_runner, find_makedwg):
        self.gateway.run_script.return_value = (0, "0")
        for tool_id in ("makedwg", "output_tgz", "output_dxf", "output_gerber", "output_drl",
                        "fengbian_2l", "fengbian_4l", "align_frame", "add_mark_smt", "endhole"):
            with self.subTest(tool_id=tool_id):
                self.assertTrue(self.service.launch_tool(tool_id).ok)
                self.gateway.run_script.assert_called_with("dist/XYTD_Runner/XYTD_Runner.exe", params=tool_id)
        find_makedwg.assert_not_called()

    @patch.object(DockService, "_find_makedwg")
    @patch.object(DockService, "_find_runner", return_value=None)
    def test_missing_runner_blocks_fengbian(self, find_runner, find_makedwg):
        result = self.service.launch_tool("fengbian_2l")
        self.assertFalse(result.ok)
        self.assertEqual(result.message, "未找到统一执行器 XYTD_Runner.exe，请先执行打包。")
        find_makedwg.assert_not_called()
        self.gateway.run_script.assert_not_called()
