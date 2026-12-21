from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from xytd_cam.core.gateway_client import GatewayClient
from xytd_cam.core.rpc_bridge import GenesisRpcBridge, RpcError, RpcServiceProxy
from xytd_cam.modules.dock import DockService
from xytd_cam.ui.contracts import DockToolItem, GenesisConnectionStatus
from xytd_cam.ui.tokens import module_version


class DockTests(unittest.TestCase):
    def setUp(self):
        self.gateway = Mock(spec=GatewayClient)
        self.service = DockService(self.gateway)

    def test_all_core_tools_are_enabled(self):
        tools = self.service.list_tools()
        self.assertEqual([tool.tool_id for tool in tools if tool.enabled],
                         ['prepare_origin', 'tidy_outline', 'zero_point', 'build_profile', 'construct_pads', 'select_pad', 'analyze_width_spacing', 'delete_plus_layers', 'copy_edit'] +
                         ["makedwg", "makedwg_smt", "output_tgz", "output_dxf", "output_gerber", "output_drl", "stretch_edge",
                          "fengbian_pnl", "fengbian_set", "align_frame", "add_mark_smt", "endhole", "gold_area",
                          "slot_add_one", "delete_dup_hole", "drill_big_small", "drill_resize", "drill_analysis",
                          "line_check", "netlist_compare",
                          "linear_separate", "surface_separate", "copper_to_mesh", "mesh_to_copper",
                          "fill_gap", "teardrop", "chamfer", "smooth_copper", "char_edit"])
        self.assertEqual(tools[0].name, "一键整理原稿")
        self.assertEqual([tool.badge for tool in tools], [module_version(tool.tool_id) for tool in tools])
        tgz = next(tool for tool in tools if tool.tool_id == "output_tgz")
        self.assertEqual((tgz.name, tgz.group), ("输出 TGZ", "资料输出"))
        self.assertEqual(tgz.keywords, ("tgz", "odb", "export", "输出tgz"))
        dxf = next(tool for tool in tools if tool.tool_id == "output_dxf")
        self.assertEqual((dxf.name, dxf.group), ("DXF 输出", "资料输出"))
        self.assertEqual(dxf.keywords, ("dxf", "output", "导出dxf", "dxf输出"))
        gerber = next(tool for tool in tools if tool.tool_id == "output_gerber")
        self.assertEqual((gerber.name, gerber.group), ("输出 GBR", "资料输出"))
        self.assertEqual(gerber.keywords, ("gbr", "gerber", "output", "输出gbr", "菲林"))
        drl = next(tool for tool in tools if tool.tool_id == "output_drl")
        self.assertEqual((drl.name, drl.group), ("钻带输出", "资料输出"))
        self.assertEqual(drl.keywords, ("drl", "drill", "zd", "excellon", "钻带", "钻带输出"))
        makedwg = next(tool for tool in tools if tool.tool_id == "makedwg")
        self.assertEqual((makedwg.name, makedwg.group), ("跑单体图", "单只处理"))
        makedwg_smt = next(tool for tool in tools if tool.tool_id == "makedwg_smt")
        self.assertEqual((makedwg_smt.name, makedwg_smt.group, makedwg_smt.badge),
                         ("跑贴片图", "单只处理", module_version("makedwg_smt")))
        self.assertIn("贴片图", makedwg_smt.keywords)
        stretch_edge = next(tool for tool in tools if tool.tool_id == "stretch_edge")
        self.assertEqual((stretch_edge.name, stretch_edge.group), ("批量拉边", "单只处理"))
        self.assertEqual(stretch_edge.keywords, ("stretch", "edge", "lb", "labian", "kaichuang", "批量拉边", "拉边", "开窗", "拉伸"))
        align_frame = next(tool for tool in tools if tool.tool_id == "align_frame")
        self.assertEqual((align_frame.name, align_frame.group), ("模板框对齐", "PNL处理"))
        self.assertEqual(align_frame.keywords, ("mk", "frame", "moban", "pnl", "模板框", "移动模板框", "对齐模板框", "打散", "pcs"))
        add_mark_smt = next(tool for tool in tools if tool.tool_id == "add_mark_smt")
        self.assertEqual(
            (add_mark_smt.name, add_mark_smt.group, add_mark_smt.badge),
            ("加 MARK/SMT", "SET处理", module_version("add_mark_smt")),
        )
        self.assertEqual(add_mark_smt.keywords, ("mark", "smt", "fiducial", "set", "定位孔", "光学点", "加mark", "加smt"))
        endhole = next(tool for tool in tools if tool.tool_id == "endhole")
        self.assertEqual((endhole.name, endhole.group), ("加尾孔", "PNL处理"))
        self.assertEqual(endhole.keywords, ("wk", "weikong", "endhole", "尾孔", "加尾孔"))
        self.assertEqual(endhole.description, "按钻孔刀径自动生成带 .drill_first_last=last 属性的尾孔")
        gold_area = next(tool for tool in tools if tool.tool_id == "gold_area")
        self.assertEqual((gold_area.name, gold_area.group, gold_area.badge),
                         ("沉镀金面积计算", "PNL处理", module_version("gold_area")))
        self.assertIn("exposed_area", gold_area.description)
        slot = next(tool for tool in tools if tool.tool_id == "slot_add_one")
        self.assertEqual((slot.name, slot.group, slot.badge),
                         ("槽孔+2", "钻孔处理", module_version("slot_add_one")))
        self.assertIn("shape=slot", slot.description)
        self.assertIn("槽孔", slot.keywords)
        line_check = next(tool for tool in tools if tool.tool_id == "line_check")
        self.assertEqual((line_check.name, line_check.group, line_check.badge),
                         ("线宽线距检查", "单只处理", module_version("line_check")))
        self.assertIn("线距", line_check.keywords)
        self.assertIn("最小线宽", line_check.description)
        dup = next(tool for tool in tools if tool.tool_id == "delete_dup_hole")
        self.assertEqual((dup.name, dup.group, dup.badge),
                         ("删除重孔", "钻孔处理", module_version("delete_dup_hole")))
        self.assertIn("重复孔", dup.keywords)
        self.assertIn("DFM", dup.description)
        for tool_id, name in (
            ("drill_big_small", "检测最大孔和最小孔"),
            ("drill_resize", "钻孔补整"),
            ("drill_analysis", "钻孔分析检查"),
        ):
            item = next(tool for tool in tools if tool.tool_id == tool_id)
            self.assertEqual((item.name, item.group, item.badge), (name, "钻孔处理", module_version(tool_id)))
        for tool in tools:
            if tool.tool_id.startswith("fengbian_"):
                self.assertIn("自动封边", tool.description)

    def test_groups_follow_process_order(self):
        self.assertEqual(self.service.list_groups(),
                         ("原稿处理", "单只处理", "钻孔处理", "SET处理", "PNL处理", "资料输出"))
        self.assertEqual(
            {group: [tool.name for tool in self.service.list_tools() if tool.group == group]
             for group in self.service.list_groups()},
            {
                "原稿处理": ['一键整理原稿', '整理外形', '图形归零点', '建立 Profile', '线路焊盘转 PAD', '选择 PAD', '分析原稿线宽线距', '删除+++层', '拷贝单片'],
                "单只处理": ["跑单体图", "跑贴片图", "批量拉边", "线宽线距检查", "网络对比",
                             "线性铜皮分离", "Surface铜皮分离", "铜皮转网格", "网格转铜皮", "快速填充网络间隙",
                             "加泪滴", "倒角", "圆滑铜皮", "字符编辑"],
                "钻孔处理": ["槽孔+2", "删除重孔", "检测最大孔和最小孔", "钻孔补整", "钻孔分析检查"],
                "SET处理": ["SET封边", "加 MARK/SMT"],
                "PNL处理": ["PNL封边", "模板框对齐", "加尾孔", "沉镀金面积计算"],
                "资料输出": ["输出 TGZ", "DXF 输出", "输出 GBR", "钻带输出"],
            },
        )
        for tool in self.service.list_tools():
            self.assertIn(tool.group, self.service.list_groups())

    def test_rejects_unknown_and_disabled_tools(self):
        planned = DockToolItem("planned", "规划工具", "资料输出", enabled=False)
        with patch.object(self.service, "list_tools", return_value=(planned,)):
            for tool_id, message in (("missing", "未找到"), ("planned", "尚未启用")):
                with self.subTest(tool_id=tool_id), self.assertRaisesRegex(ValueError, message):
                    self.service.create_tool_service(tool_id)
        self.gateway.run_script.assert_not_called()

    @patch.object(DockService, "_find_runner", return_value=None)
    def test_missing_executable_is_deferred_until_rpc_call(self, find_runner):
        service = DockService(self.gateway)
        proxy = service.create_tool_service("makedwg")
        find_runner.assert_not_called()
        with self.assertRaisesRegex(RpcError, "未找到统一执行器") as exc:
            proxy.load_context()
        self.assertEqual(exc.exception.code, "runner_missing")
        find_runner.assert_called_once_with()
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
            with patch("xytd_cam.modules.dock.__file__", str(root / "src/xytd_cam/modules/dock.py")), patch.object(
                sys, "frozen", False, create=True,
            ):
                self.assertEqual(self.service._find_runner(), sibling)
                suite = dist / "XYTD_CAM_Suite" / filename
                suite.parent.mkdir()
                suite.touch()
                self.assertEqual(self.service._find_runner(), suite)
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

    def test_default_bridge_is_created_once_with_existing_gateway_and_finder(self):
        with patch("xytd_cam.modules.dock.GenesisRpcBridge") as bridge_type:
            service = DockService(self.gateway)
            bridge_type.assert_called_once_with(gateway=self.gateway, runner_finder=service._find_runner)
            for tool_id in ("makedwg", "fengbian_pnl"):
                proxy = service.create_tool_service(tool_id)
                self.assertIs(proxy.load_context(), bridge_type.return_value.call.return_value)
                bridge_type.return_value.call.assert_called_with(tool_id, "load_context", (), {})

    def test_all_tools_use_proxies_on_injected_shared_bridge(self):
        bridge = Mock(spec=GenesisRpcBridge)
        service = DockService(self.gateway, bridge=bridge)
        tools = service.list_tools()
        self.assertEqual(len(tools), 38)
        proxies = [service.create_tool_service(tool.tool_id) for tool in tools]
        bridge.call.assert_not_called()
        for tool, proxy in zip(tools, proxies):
            with self.subTest(tool_id=tool.tool_id):
                self.assertIsInstance(proxy, RpcServiceProxy)
                self.assertIs(proxy.load_context(), bridge.call.return_value)
                bridge.call.assert_called_with(tool.tool_id, "load_context", (), {})
        self.gateway.run_script.assert_not_called()
