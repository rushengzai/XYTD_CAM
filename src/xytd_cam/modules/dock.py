"""贴边侧栏的工具目录、会话状态和调度入口。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Optional, Tuple

from xytd_cam.core.gateway_client import GatewayClient
from xytd_cam.ui.contracts import (
    DockLaunchResult, DockServiceProtocol, DockToolItem, GenesisConnectionStatus,
)
from xytd_cam.ui.tokens import module_version

TOOLS = (
    DockToolItem(
        tool_id="makedwg", name="跑单体图", group="出图与输出",
        keywords=("dt", "dantitu", "makedwg", "dwg"),
        description="按矩阵层顺序自动排版生成 <STEP>-dwg 单体图", badge=module_version("makedwg"),
    ),
    DockToolItem(
        tool_id="output_tgz", name="输出 TGZ", group="出图与输出",
        keywords=("tgz", "odb", "export", "输出tgz"),
        description="导出当前料号完整 ODB++ (.tgz) 归档文件", enabled=True, badge=module_version("output_tgz"),
    ),
    DockToolItem(
        tool_id="output_dxf", name="DXF 输出", group="出图与输出",
        keywords=("dxf", "output", "导出dxf", "dxf输出"),
        description="按设定层与镜像/缩放参数导出 AutoCAD 2002 DXF 图档", enabled=True, badge=module_version("output_dxf"),
    ),
    DockToolItem(
        tool_id="output_gerber", name="输出 GBR", group="出图与输出",
        keywords=("gbr", "gerber", "output", "输出gbr", "菲林"),
        description="输出 Gerber 274X (3.5 mm) 菲林资料，支持逐层涨缩/镜像/正负片", enabled=True,
        badge=module_version("output_gerber"),
    ),
    DockToolItem(
        tool_id="output_drl", name="钻带输出", group="出图与输出",
        keywords=("drl", "drill", "zd", "excellon", "钻带", "钻带输出"),
        description="按 lt_excellon 机台与涨缩参数导出 Excellon 钻孔带文件", enabled=True,
        badge=module_version("output_drl"),
    ),
    DockToolItem("fengbian_2l", "2 层封边", "拼板与封边",
                 keywords=("2l", "2c", "fb", "fengbian", "2层封边"),
                 description="检查必需图层并执行 2 层拼板封边", badge=module_version("fengbian_2l")),
    DockToolItem("fengbian_4l", "4 层封边", "拼板与封边",
                 keywords=("4l", "4c", "fb", "fengbian", "4层封边"),
                 description="检查必需图层并执行 4 层拼板封边", badge=module_version("fengbian_4l")),
    DockToolItem(
        tool_id="align_frame", name="模板框对齐", group="拼板与封边",
        keywords=("mk", "frame", "moban", "pnl", "模板框", "移动模板框", "对齐模板框", "打散", "pcs"),
        description="自动对齐 PNL 模板框高度，并一键填入板宽/板高/PCS 与打散顶边文字",
        enabled=True, badge=module_version("align_frame"),
    ),
    DockToolItem(
        tool_id="add_mark_smt", name="加 MARK/SMT", group="拼板与封边",
        keywords=("mark", "smt", "fiducial", "set", "定位孔", "光学点", "加mark", "加smt"),
        description="在 set 四角自动生成标准 MARK 点与 SMT 定位孔（含右下防呆）",
        enabled=True, badge=module_version("add_mark_smt"),
    ),
    DockToolItem(
        tool_id="endhole", name="加尾孔", group="钻孔与外形",
        keywords=("wk", "weikong", "endhole", "尾孔", "加尾孔"),
        description="按钻孔刀径自动生成带 .drill_first_last=last 属性的尾孔",
        enabled=True, badge=module_version("endhole"),
    ),
)


class DockService(DockServiceProtocol):
    def __init__(self, gateway: Optional[GatewayClient] = None) -> None:
        self._gateway = gateway if gateway is not None else GatewayClient()

    def list_tools(self) -> Tuple[DockToolItem, ...]:
        return TOOLS

    def check_connection(self) -> GenesisConnectionStatus:
        try:
            sessions = self._gateway.list_sessions()
        except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
            return GenesisConnectionStatus(False, message=f"Gateway 不可用：{exc}")
        if not sessions:
            return GenesisConnectionStatus(False, message="未检测到运行中的 Genesis")
        return GenesisConnectionStatus(True, sessions[0], "Genesis 已连接")

    def launch_tool(self, tool_id: str) -> DockLaunchResult:
        tool = next((item for item in self.list_tools() if item.tool_id == tool_id), None)
        if tool is None:
            return DockLaunchResult(False, tool_id, "未找到该工具。")
        if not tool.enabled:
            return DockLaunchResult(False, tool_id, f"{tool.name}尚未启用。")
        exe = self._find_runner()
        kwargs = {"params": tool_id}
        if exe is None:
            if tool_id != "makedwg":
                return DockLaunchResult(False, tool_id, "未找到统一执行器 XYTD_Runner.exe，请先执行打包。")
            exe = self._find_makedwg()
            if exe is None:
                return DockLaunchResult(False, tool_id, "未找到跑单体图程序，请先执行打包。")
            kwargs = {}
        try:
            status, output = self._gateway.run_script(exe.as_posix(), **kwargs)
        except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
            return DockLaunchResult(False, tool_id, f"启动{tool.name}失败：{exc}")
        if status != 0:
            message = f"启动{tool.name}失败（状态码 {status}）"
            return DockLaunchResult(False, tool_id, f"{message}：{output}" if output else message)
        return DockLaunchResult(True, tool_id, f"已调用 Genesis 启动{tool.name}。")

    @staticmethod
    def _find_makedwg() -> Optional[Path]:
        return DockService._find_executable("XYTD_MakeDwg")

    @staticmethod
    def _find_runner() -> Optional[Path]:
        return DockService._find_executable("XYTD_Runner")

    @staticmethod
    def _find_executable(name: str) -> Optional[Path]:
        filename = f"{name}.exe"
        relative = Path(name) / filename
        if getattr(sys, "frozen", False):
            folder = Path(sys.executable).resolve().parent
            candidates = (
                folder / filename,
                folder / relative,
                folder.parent / relative,
                folder / "tools" / relative,
            )
        else:
            candidates = (Path(__file__).resolve().parents[3] / "dist" / relative,)
        return next((path for path in candidates if path.is_file()), None)
