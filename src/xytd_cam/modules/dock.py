"""贴边侧栏的工具目录、会话状态和调度入口。"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Optional, Tuple

from xytd_cam.core.gateway_client import GatewayClient
from xytd_cam.core.rpc_bridge import GenesisRpcBridge, create_rpc_service, find_executable
from xytd_cam.contracts import DockToolItem, GenesisConnectionStatus, module_version

# 侧栏分组显示顺序的单一真源：按现场制程流程排列。
GROUP_ORDER = ("原稿处理", "单片处理", "钻孔处理", "SET 处理", "PNL 处理", "资料导出")

TOOLS = (
    DockToolItem("prepare_origin", "一键整理", "原稿处理",
                 keywords=("一键整理原稿",), description="整理外形、归零、建立 Profile，外形异常时在归零前暂停", badge=module_version("prepare_origin")),
    DockToolItem("tidy_outline", "整理外形", "原稿处理",
                 description="统一 r1 线宽，检查并定位异常轮廓", badge=module_version("tidy_outline")),
    DockToolItem("zero_point", "图形归零", "原稿处理",
                 keywords=("图形归零点",), description="以外框最底边左端点归零，所有图层与已有 Profile 同步移动，允许负 X", badge=module_version("zero_point")),
    DockToolItem("build_profile", "建立 Profile", "原稿处理",
                 description="从外围闭合轮廓生成板边界", badge=module_version("build_profile")),
    DockToolItem("construct_pads", "焊盘转 PAD", "原稿处理",
                 keywords=("线路焊盘转 PAD",), description="在临时层转换焊盘，对比铜面后写回", badge=module_version("construct_pads")),
    DockToolItem("select_pad", "全选 PAD", "原稿处理",
                 keywords=("选择 PAD",), description="选中当前工作层的全部焊盘", badge=module_version("select_pad")),
    DockToolItem("analyze_width_spacing", "原稿线宽线距", "原稿处理",
                 keywords=("分析原稿线宽线距",), description="检查原稿中勾选线路层的最小线宽和最小线距", badge=module_version("analyze_width_spacing")),
    DockToolItem("delete_plus_layers", "删除+++层", "原稿处理",
                 description="勾选清理料号矩阵中以三个加号结尾的图层", badge=module_version("delete_plus_layers")),
    DockToolItem("copy_edit", "创建单片", "原稿处理",
                 keywords=("拷贝单片",), description="从原稿创建单片，不覆盖已有单片", badge=module_version("copy_edit")),
    DockToolItem(
        tool_id="makedwg", name="生成单体图", group="单片处理",
        keywords=("dt", "dantitu", "makedwg", "dwg", "跑单体图"),
        description="按矩阵层顺序自动排版生成 <STEP>-dwg 单体图", badge=module_version("makedwg"),
    ),
    DockToolItem(
        tool_id="makedwg_smt", name="生成贴片图", group="单片处理",
        keywords=("smt", "tp", "tiepian", "tiepiantu", "makedwg_smt", "贴片图", "跑贴片图", "bom", "excel"),
        description="GW-GTP/GW-GTO 与 GW-GBP/GW-GBO 同位置叠放，按丝印/锡膏生成 <STEP>-smt-silk、<STEP>-smt-paste 两层，可导入 Excel BOM 并导出 <JOB>-贴片图.dxf",
        badge=module_version("makedwg_smt"),
    ),
    DockToolItem(
        tool_id="output_tgz", name="导出 TGZ", group="资料导出",
        keywords=("tgz", "odb", "export", "输出tgz", "输出 TGZ"),
        description="导出当前料号完整 ODB++ (.tgz) 归档文件", badge=module_version("output_tgz"),
    ),
    DockToolItem(
        tool_id="output_dxf", name="导出 DXF", group="资料导出",
        keywords=("dxf", "output", "导出dxf", "dxf输出", "DXF 输出"),
        description="按设定层与镜像/缩放参数导出 AutoCAD 2002 DXF 图档", badge=module_version("output_dxf"),
    ),
    DockToolItem(
        tool_id="output_gerber", name="导出 GBR", group="资料导出",
        keywords=("gbr", "gerber", "output", "输出gbr", "菲林", "输出 GBR"),
        description="输出 Gerber 274X (3.5 mm) 菲林资料，支持逐层涨缩/镜像/正负片",
        badge=module_version("output_gerber"),
    ),
    DockToolItem(
        tool_id="output_drl", name="导出钻带", group="资料导出",
        keywords=("drl", "drill", "zd", "excellon", "钻带", "钻带输出"),
        description="按涨缩参数使用 xytd_excellon 独立机台或通用机台导出 Excellon 钻带",
        badge=module_version("output_drl"),
    ),
    DockToolItem(
        tool_id="stretch_edge", name="批量拉边", group="单片处理",
        keywords=("stretch", "edge", "lb", "labian", "kaichuang", "批量拉边", "拉边", "开窗", "拉伸"),
        description="按 Profile 或参考层边缘批量精准拉伸当前层选中闭合线框的指定边",
        badge=module_version("stretch_edge"),
    ),
    DockToolItem(
        tool_id="align_frame", name="对齐模板框", group="PNL 处理",
        keywords=("mk", "frame", "moban", "pnl", "模板框", "移动模板框", "对齐模板框", "打散", "pcs", "模板框对齐"),
        description="自动对齐 PNL 模板框高度，并一键填入板宽/板高/PCS 与打散顶边文字",
        badge=module_version("align_frame"),
    ),
    DockToolItem(
        tool_id="add_mark_smt", name="加 MARK 点与定位孔", group="SET 处理",
        keywords=("mark", "smt", "fiducial", "set", "定位孔", "光学点", "加mark", "加smt", "加 MARK/SMT"),
        description="在 set 四角自动生成标准 MARK 点与 SMT 定位孔（含右下防呆）",
        badge=module_version("add_mark_smt"),
    ),
    DockToolItem("fengbian_set", "SET封边", "SET 处理",
                 keywords=("set", "fb", "fengbian", "set封边", "封边", "自动封边", "连片"),
                 description="在 SET（连片）Step 按实际层自动封边（2~10 层，Step margin 0.15 mm、S&R margin 0.3 mm），整对缺层自动跳过",
                 badge=module_version("fengbian_set")),
    DockToolItem(
        tool_id="endhole", name="加尾孔", group="PNL 处理",
        keywords=("wk", "weikong", "endhole", "尾孔", "加尾孔"),
        description="按钻孔刀径自动生成带 .drill_first_last=last 属性的尾孔",
        badge=module_version("endhole"),
    ),
    DockToolItem("fengbian_pnl", "PNL封边", "PNL 处理",
                 keywords=("pnl", "fb", "fengbian", "pnl封边", "封边", "自动封边"),
                 description="在 PNL（拼板）Step 按实际层自动封边（2~10 层，间距 0.3 mm），整对缺层自动跳过",
                 badge=module_version("fengbian_pnl")),
    DockToolItem("fengbian_mesh_pnl", "网格PNL封边", "PNL 处理",
                 keywords=("mesh", "网格", "网格封边", "pnl", "fb", "fengbian", "封边", "自动封边"),
                 description="在 PNL 按实际层自动封边，铺设 45° 交叉网格并补四周实心铜",
                 badge=module_version("fengbian_mesh_pnl")),
    DockToolItem("fengbian_vent_pnl", "排气槽PNL封边", "PNL 处理",
                 keywords=("vent", "排气槽", "45", "135", "pnl", "fb", "fengbian", "封边", "自动封边"),
                 description="在 PNL 按各层角度自动封边，铺设 45° 或 135° 排气槽",
                 badge=module_version("fengbian_vent_pnl")),
    DockToolItem("fengbian_complex", "复杂产品封边", "PNL 处理",
                 keywords=("complex", "复杂产品", "实心铜", "网格", "排气槽", "pnl", "fb", "fengbian", "封边", "自动封边"),
                 description="在 PNL 按各层样式自动封边，支持实心铜、网格和排气槽",
                 badge=module_version("fengbian_complex")),
    DockToolItem(
        tool_id="gold_area", name="计算金面积", group="PNL 处理",
        keywords=("gold", "area", "jin", "mianji", "沉镀金", "沉镀金面积计算", "镀金面积", "算金面积", "金面积", "沉金", "化金", "裸铜", "exposed"),
        description="按阻焊开窗露铜口径统计整板沉镀金面积（Genesis exposed_area），只报数、零残留",
        badge=module_version("gold_area"),
    ),
    DockToolItem(
        tool_id="slot_add_one", name="槽刀 +2μm", group="钻孔处理",
        keywords=("slot", "caokong", "weishu", "tail", "槽孔", "槽孔尾数", "槽孔+2",
                  "槽孔加二", "尾数+2", "尾数加二", "slotaddone", "slotaddone.lt"),
        description="按层把槽孔刀（shape=slot）的 drill_size 增加 2 µm（500→502），圆孔刀不动",
        badge=module_version("slot_add_one"),
    ),
    DockToolItem(
        tool_id="delete_dup_hole", name="删除重孔", group="钻孔处理",
        keywords=("dup", "duplicate", "duplicated", "chongkong", "delete", "删除重孔", "重孔",
                  "重复孔", "删重孔", "deletedup", "deletedup.lt"),
        description="按 DFM 检查表删除钻孔层内的重复孔（Duplicate），执行后不留临时层",
        badge=module_version("delete_dup_hole"),
    ),
    DockToolItem(
        tool_id="drill_resize", name="钻孔取整", group="钻孔处理",
        keywords=("drill", "resize", "compensate", "analysis", "spacing", "check", "钻孔补整", "钻孔补偿",
                  "钻孔取整", "钻孔距离", "最小钻孔距离", "钻孔距离分析检查", "钻孔分析检查", "孔距", "最小孔距", "取整", "0.05", "big", "small", "diameter",
                  "最大孔", "最小孔", "孔径", "检测最大孔和最小孔", "最大最小孔", "钻孔检查与补整"),
        description="查看最大、最小孔径，在 Genesis 用标尺定位最小孔距，圆孔刀按 0.05 mm 取整或自定义目标孔径",
        badge=module_version("drill_resize"),
    ),
    DockToolItem(
        tool_id="line_check", name="单片线宽线距", group="单片处理",
        keywords=("line", "spacing", "width", "xiankuan", "xianju", "线宽", "线距",
                  "线宽线距", "线宽线距检查", "最小线宽", "最小线距", "signal"),
        description="按 DFM 信号层检查表统计最小线距与最小线宽，报出数值与出现处数",
        badge=module_version("line_check"),
    ),
    DockToolItem(
        tool_id="impedance_adjust", name="阻抗线调整", group="单片处理",
        keywords=("impedance", "differential", "zukang", "zk", "阻抗线", "差分对", "差分线", "调距", "修线"),
        description="将当前工作层预选的差分线自动配对，按目标线宽和净距居中调整并修复过渡段",
        badge=module_version("impedance_adjust"),
    ),
    DockToolItem(
        tool_id="netlist_compare", name="网络对比", group="单片处理",
        keywords=("netlist", "netcompare", "network", "wangluo", "网络", "网络对比", "网表", "开短路", "比对"),
        description="重算并同步参考网络表（ref）后比对参考与目标 Step，统计短路与开路并定位到 Genesis 比对页",
        badge=module_version("netlist_compare"),
    ),
    DockToolItem(
        tool_id="linear_separate", name="分离线性铜皮", group="单片处理",
        keywords=("linear", "separate", "xianxing", "线性", "铜皮分离", "fill_to_outline", "线性铜皮分离"),
        description="通过 Genesis DFM 自动识别线性铺铜分离至独立后缀层并清理原层被包络线弧",
        # 生产停用口径见 specs/linear_separate.md，待专项放行决定。
        enabled=True, badge=module_version("linear_separate"),
    ),
    DockToolItem(
        tool_id="surface_separate", name="分离面铜", group="单片处理",
        keywords=("surface", "separate", "tongpi", "铜皮分离", "Surface铜皮分离"),
        description="逐层分离 signal/mixed 层 surface 至独立后缀层，可选同步移出被包络外框线",
        badge=module_version("surface_separate"),
    ),
    DockToolItem(
        tool_id="copper_to_mesh", name="铜皮转网格", group="单片处理",
        keywords=("mesh", "grid", "tongpi", "铜皮", "网格", "铜皮转网格"),
        description="在隔离临时层将铜皮转为 45° 交叉网格并写回，支持整板（仅 surface）与局部预选",
        badge=module_version("copper_to_mesh"),
    ),
    DockToolItem(
        tool_id="mesh_to_copper", name="网格转铜皮", group="单片处理",
        keywords=("grid", "copper", "wangge", "网格", "铜皮", "网格转铜皮"),
        description="在隔离临时层将网格还原为实心铜皮并按填孔阈值保留大开窗，支持整板与局部预选",
        badge=module_version("mesh_to_copper"),
    ),
    DockToolItem(
        tool_id="fill_gap", name="填充网络间隙", group="单片处理",
        keywords=("fill", "sliver", "gap", "填充", "间隙", "网络间隙", "clean_holes", "快速填充网络间隙"),
        description="调用 Genesis DFM valor_dfm_clean_holes 按设定间隙阈值填充信号层网络碎缝",
        badge=module_version("fill_gap"),
    ),
    DockToolItem(
        tool_id="teardrop", name="加泪滴", group="单片处理",
        keywords=("teardrop", "leidi", "泪滴", "加泪滴", "tear_drop"),
        description="调用 Genesis DFM frontline_dfm_tear_drop 按设定单边间距添加 Filleted 泪滴",
        badge=module_version("teardrop"),
    ),
    DockToolItem(
        tool_id="chamfer", name="倒角", group="单片处理",
        keywords=("chamfer", "daojiao", "倒角", "线路倒角", "smooth_joints"),
        description="调用 Genesis DFM smooth_joints 按设定倒角半径优化信号层转角与瓶颈",
        badge=module_version("chamfer"),
    ),
    DockToolItem(
        tool_id="smooth_copper", name="铜皮平滑", group="单片处理",
        keywords=("smooth", "yuanhua", "圆滑", "圆滑铜皮", "surface"),
        description="在隔离临时层按档位（100/200/300 µm）圆滑信号层铜皮并安全写回，异常保留备份",
        badge=module_version("smooth_copper"),
    ),
    DockToolItem(
        tool_id="char_edit", name="字符编辑", group="单片处理",
        keywords=("char", "text", "zifu", "转圆点字", "字符", "字符编辑", "字符处理", "圆点字", "丝印"),
        description="将当前活动工作层框选文字打散并重建为圆点阵列字符，支持连续框选与逐字缩放重排",
        badge=module_version("char_edit"),
    ),
)


class DockService:
    def __init__(
        self, gateway: Optional[GatewayClient] = None, bridge: Optional[GenesisRpcBridge] = None,
    ) -> None:
        self._gateway = gateway if gateway is not None else GatewayClient()
        self._bridge = bridge if bridge is not None else GenesisRpcBridge(
            gateway=self._gateway, runner_finder=self._find_runner,
        )

    def list_tools(self) -> Tuple[DockToolItem, ...]:
        return TOOLS

    def list_groups(self) -> Tuple[str, ...]:
        return GROUP_ORDER

    def list_open_targets(self):
        """与工具启动共用同一把桥锁，清单与自动目标来自同一次只读识别。"""
        from xytd_cam.core.job_scope import JobScope

        with self._bridge._lock:
            scope = JobScope.discover(self._bridge._gateway, self._bridge._directory())
        return scope.choices, (scope.job, scope.step) if scope.job and scope.step else None

    def check_connection(self) -> GenesisConnectionStatus:
        try:
            sessions = self._gateway.list_sessions()
        except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
            return GenesisConnectionStatus(False, message=f"Gateway 不可用：{exc}")
        if not sessions:
            return GenesisConnectionStatus(False, message="未检测到运行中的 Genesis")
        return GenesisConnectionStatus(True, sessions[0], "Genesis 已连接")

    def create_tool_service(self, tool_id: str) -> object:
        tool = next((item for item in self.list_tools() if item.tool_id == tool_id), None)
        if tool is None:
            raise ValueError(f"未找到工具：{tool_id}")
        if not tool.enabled:
            raise ValueError(f"{tool.name}尚未启用。")
        return create_rpc_service(tool_id, self._bridge, interactive=True)

    @staticmethod
    def _find_runner() -> Optional[Path]:
        return DockService._find_executable("XYTD_Runner")

    @staticmethod
    def _find_executable(name: str) -> Optional[Path]:
        return find_executable(name, Path(__file__).resolve().parents[3])
