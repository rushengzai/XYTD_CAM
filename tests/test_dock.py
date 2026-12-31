from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from xytd_cam.core.gateway_client import GatewayClient
from xytd_cam.core.rpc_bridge import GenesisRpcBridge, RpcError, RpcServiceProxy
from xytd_cam.modules.dock import DockService
from xytd_cam.contracts import DockToolItem, GenesisConnectionStatus
from xytd_cam.ui.theme.tokens import module_version
from tests.temp_paths import temp_dir


class DockTests(unittest.TestCase):
    def test_frozen_preview_reports_missing_service(self):
        from xytd_cam import app_dock

        with (
            patch.object(sys, "frozen", True, create=True),
            patch.object(sys, "argv", ["XYTD_Dock", "--preview"]),
            patch.dict(sys.modules, {"xytd_cam.ui.previews.preview": None}),
            patch.object(app_dock, "show_error_dialog") as report,
        ):
            self.assertEqual(app_dock.main(), 1)
        report.assert_called_once_with("离线预览不可用", "当前生产版本不包含离线预览模块，请在源码环境运行预览。")

    def test_preview_does_not_mask_unrelated_missing_dependency(self):
        from xytd_cam import app_dock

        error = ModuleNotFoundError(name="xytd_cam.ui.theme.tokens")
        with (
            patch.object(sys, "argv", ["XYTD_Dock", "--preview"]),
            patch("builtins.__import__", side_effect=error),
            self.assertRaises(ModuleNotFoundError) as caught,
        ):
            app_dock.main()
        self.assertIs(caught.exception, error)

    def setUp(self):
        self.gateway = Mock(spec=GatewayClient)
        self.service = DockService(self.gateway)

    def test_all_core_tools_are_enabled(self):
        tools = self.service.list_tools()
        self.assertEqual([tool.tool_id for tool in tools if tool.enabled],
                         ['prepare_origin', 'tidy_outline', 'zero_point', 'build_profile', 'construct_pads', 'select_pad', 'analyze_width_spacing', 'delete_plus_layers', 'copy_edit'] +
                         ["makedwg", "makedwg_smt", "output_tgz", "output_dxf", "output_gerber", "output_drl", "stretch_edge",
                          "align_frame", "add_mark_smt", "fengbian_set", "endhole", "fengbian_pnl",
                          "fengbian_mesh_pnl", "fengbian_vent_pnl", "fengbian_complex", "gold_area",
                          "slot_add_one", "delete_dup_hole", "drill_resize",
                          "line_check", "impedance_adjust", "netlist_compare",
                          "linear_separate", "surface_separate", "copper_to_mesh", "mesh_to_copper",
                          "fill_gap", "teardrop", "chamfer", "smooth_copper", "char_edit"])
        self.assertEqual(tools[0].name, "一键整理")
        self.assertEqual([tool.badge for tool in tools], [module_version(tool.tool_id) for tool in tools])
        tgz = next(tool for tool in tools if tool.tool_id == "output_tgz")
        self.assertEqual((tgz.name, tgz.group), ("导出 TGZ", "资料导出"))
        self.assertEqual(tgz.keywords, ("tgz", "odb", "export", "输出tgz", "输出 TGZ"))
        dxf = next(tool for tool in tools if tool.tool_id == "output_dxf")
        self.assertEqual((dxf.name, dxf.group), ("导出 DXF", "资料导出"))
        self.assertEqual(dxf.keywords, ("dxf", "output", "导出dxf", "dxf输出", "DXF 输出"))
        gerber = next(tool for tool in tools if tool.tool_id == "output_gerber")
        self.assertEqual((gerber.name, gerber.group), ("导出 GBR", "资料导出"))
        self.assertEqual(gerber.keywords, ("gbr", "gerber", "output", "输出gbr", "菲林", "输出 GBR"))
        drl = next(tool for tool in tools if tool.tool_id == "output_drl")
        self.assertEqual((drl.name, drl.group), ("导出钻带", "资料导出"))
        self.assertEqual(drl.keywords, ("drl", "drill", "zd", "excellon", "钻带", "钻带输出"))
        makedwg = next(tool for tool in tools if tool.tool_id == "makedwg")
        self.assertEqual((makedwg.name, makedwg.group), ("生成单体图", "单片处理"))
        makedwg_smt = next(tool for tool in tools if tool.tool_id == "makedwg_smt")
        self.assertEqual((makedwg_smt.name, makedwg_smt.group, makedwg_smt.badge),
                         ("生成贴片图", "单片处理", module_version("makedwg_smt")))
        self.assertIn("贴片图", makedwg_smt.keywords)
        stretch_edge = next(tool for tool in tools if tool.tool_id == "stretch_edge")
        self.assertEqual((stretch_edge.name, stretch_edge.group), ("批量拉边", "单片处理"))
        self.assertEqual(stretch_edge.keywords, ("stretch", "edge", "lb", "labian", "kaichuang", "批量拉边", "拉边", "开窗", "拉伸"))
        align_frame = next(tool for tool in tools if tool.tool_id == "align_frame")
        self.assertEqual((align_frame.name, align_frame.group), ("对齐模板框", "PNL 处理"))
        self.assertEqual(align_frame.keywords, ("mk", "frame", "moban", "pnl", "模板框", "移动模板框", "对齐模板框", "打散", "pcs", "模板框对齐"))
        add_mark_smt = next(tool for tool in tools if tool.tool_id == "add_mark_smt")
        self.assertEqual(
            (add_mark_smt.name, add_mark_smt.group, add_mark_smt.badge),
            ("加 MARK 点与定位孔", "SET 处理", module_version("add_mark_smt")),
        )
        self.assertEqual(add_mark_smt.keywords, ("mark", "smt", "fiducial", "set", "定位孔", "光学点", "加mark", "加smt", "加 MARK/SMT"))
        endhole = next(tool for tool in tools if tool.tool_id == "endhole")
        self.assertEqual((endhole.name, endhole.group), ("加尾孔", "PNL 处理"))
        self.assertEqual(endhole.keywords, ("wk", "weikong", "endhole", "尾孔", "加尾孔"))
        self.assertEqual(endhole.description, "按钻孔刀径自动生成带 .drill_first_last=last 属性的尾孔")
        gold_area = next(tool for tool in tools if tool.tool_id == "gold_area")
        self.assertEqual((gold_area.name, gold_area.group, gold_area.badge),
                         ("计算金面积", "PNL 处理", module_version("gold_area")))
        self.assertIn("exposed_area", gold_area.description)
        slot = next(tool for tool in tools if tool.tool_id == "slot_add_one")
        self.assertEqual((slot.name, slot.group, slot.badge),
                         ("槽刀 +2μm", "钻孔处理", module_version("slot_add_one")))
        self.assertIn("shape=slot", slot.description)
        self.assertIn("槽孔", slot.keywords)
        line_check = next(tool for tool in tools if tool.tool_id == "line_check")
        self.assertEqual((line_check.name, line_check.group, line_check.badge),
                         ("单片线宽线距", "单片处理", module_version("line_check")))
        self.assertIn("线距", line_check.keywords)
        self.assertIn("最小线宽", line_check.description)
        impedance = next(tool for tool in tools if tool.tool_id == "impedance_adjust")
        self.assertEqual((impedance.name, impedance.group, impedance.badge),
                         ("阻抗线调整", "单片处理", module_version("impedance_adjust")))
        self.assertIn("差分线", impedance.keywords)
        self.assertIn("预选", impedance.description)
        netlist = next(tool for tool in tools if tool.tool_id == "netlist_compare")
        self.assertEqual((netlist.name, netlist.group, netlist.badge),
                         ("网络对比", "单片处理", module_version("netlist_compare")))
        self.assertIn("网络", netlist.keywords)
        self.assertIn("短路", netlist.description)
        dup = next(tool for tool in tools if tool.tool_id == "delete_dup_hole")
        self.assertEqual((dup.name, dup.group, dup.badge),
                         ("删除重孔", "钻孔处理", module_version("delete_dup_hole")))
        self.assertIn("重复孔", dup.keywords)
        self.assertIn("DFM", dup.description)
        resize = next(tool for tool in tools if tool.tool_id == "drill_resize")
        self.assertEqual((resize.name, resize.group, resize.badge),
                         ("钻孔取整", "钻孔处理", module_version("drill_resize")))
        char = next(tool for tool in tools if tool.tool_id == "char_edit")
        self.assertIn("转圆点字", char.keywords)
        for keyword in ("钻孔取整", "钻孔距离", "最小钻孔距离", "最小孔距", "钻孔距离分析检查",
                        "最大孔", "最小孔", "孔径", "检测最大孔和最小孔", "孔距"):
            self.assertIn(keyword, resize.keywords)
        for tool in tools:
            if tool.tool_id.startswith("fengbian_"):
                self.assertIn("自动封边", tool.description)

    def test_groups_follow_process_order(self):
        self.assertEqual(self.service.list_groups(),
                         ("原稿处理", "单片处理", "钻孔处理", "SET 处理", "PNL 处理", "资料导出"))
        self.assertEqual(
            {group: [tool.name for tool in self.service.list_tools() if tool.group == group]
             for group in self.service.list_groups()},
            {
                "原稿处理": ['一键整理', '整理外形', '图形归零', '建立 Profile', '焊盘转 PAD', '全选 PAD', '原稿线宽线距', '删除+++层', '创建单片'],
                "单片处理": ["生成单体图", "生成贴片图", "批量拉边", "单片线宽线距", "阻抗线调整", "网络对比",
                             "分离线性铜皮", "分离面铜", "铜皮转网格", "网格转铜皮", "填充网络间隙",
                             "加泪滴", "倒角", "铜皮平滑", "字符编辑"],
                "钻孔处理": ["槽刀 +2μm", "删除重孔", "钻孔取整"],
                "SET 处理": ["加 MARK 点与定位孔", "SET封边"],
                "PNL 处理": ["对齐模板框", "加尾孔", "PNL封边", "网格PNL封边", "排气槽PNL封边",
                             "复杂产品封边", "计算金面积"],
                "资料导出": ["导出 TGZ", "导出 DXF", "导出 GBR", "导出钻带"],
            },
        )
        for tool in self.service.list_tools():
            self.assertIn(tool.group, self.service.list_groups())

    def test_rejects_unknown_and_disabled_tools(self):
        planned = DockToolItem("planned", "规划工具", "资料导出", enabled=False)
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
        with temp_dir() as folder:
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
                self.assertIs(proxy.load_context(), bridge_type.return_value._call.return_value)
                bridge_type.return_value._call.assert_called_with(tool_id, "load_context", (), {}, owner=proxy)

    def test_all_tools_use_proxies_on_injected_shared_bridge(self):
        bridge = Mock(spec=GenesisRpcBridge)
        service = DockService(self.gateway, bridge=bridge)
        tools = service.list_tools()
        self.assertEqual(len(tools), 40)
        proxies = [service.create_tool_service(tool.tool_id) for tool in tools]
        bridge._call.assert_not_called()
        bridge.call.assert_not_called()
        for tool, proxy in zip(tools, proxies):
            with self.subTest(tool_id=tool.tool_id):
                self.assertIsInstance(proxy, RpcServiceProxy)
                self.assertIs(proxy.load_context(), bridge._call.return_value)
                bridge._call.assert_called_with(tool.tool_id, "load_context", (), {}, owner=proxy)
        self.gateway.run_script.assert_not_called()
