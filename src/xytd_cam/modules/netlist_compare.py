"""网络对比：按录制命令链打开 Genesis Netlist Compare 窗口对比 orig 与 edit。

需求来源：`需求采集_网络对比_20261213_222645.zip`（JOB=2p43217a0，STEP=orig/edit）。
命令序列与全部参数逐字照录制，不擅自增删；不在自己的窗体里复刻结果表，
最终由 Genesis 自带的 netlist_compare（display=yes）弹出对比窗口给用户看。

**Genesis 通信铁律**：`script_run` 的 `name` 必须直传 EXE 路径，绝不套 `.csh`
（见 specs/genesis_pitfalls.md 第 13 条）——否则子进程拿不到 COM 管道，全线失败。
"""

from __future__ import annotations

import logging
import os
from typing import List, Optional, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.ui.contracts import (
    NetlistCompareContext, NetlistCompareRequest, NetlistCompareResult,
    NetlistCompareServiceProtocol,
)

logger = logging.getLogger(__name__)

# 录制里的脚本路径直传（Genesis 通信铁律：不套 .csh）
NETLIST_SCRIPT = "C:/genesis/AutoCAM.LT/NetList.LT.exe"
SCRIPT_PARAMS = "netlist"

# 对比的两个 Step 与层 context 写死（采集包口径：严格照抄）
STEP_ORIG = "orig"
STEP_EDIT = "edit"
MATRIX_CONTEXT_LAYER = "gko"

# netlist_compare 全部参数逐字照录制固定（display=yes：由 Genesis 弹窗显示结果）
# job1/job2 在录制里是当前料号，运行时用实际 job 替换（用 None 作哨兵）
_JOB_SENTINEL = object()
NETLIST_COMPARE_PARAMS: Tuple[Tuple[str, object], ...] = (
    ("filter_attr_diff", "no"), ("type1", "ref"), ("step1", STEP_ORIG),
    ("filter_ignore_net_names", "no"), ("type2", "ref"),
    ("filter_extra_on_pad", "no"), ("display", "yes"),
    ("filter_nfp", "no"), ("filter_cad_problem", "no"),
    ("step2", STEP_EDIT), ("job1", _JOB_SENTINEL),
    ("job2", _JOB_SENTINEL),
)

# 录制的配置参数文本（随 netlist_compare 命令回显，仅存档，不作为命令参数发送）
CONFIG_ECHO = (
    "Configuration Parameter Values for Netlist Compare\n"
    "==================================================\n"
    " net_report_missing_extra - false\n"
    " net_compare_ignore_inner_net_points - false\n"
    " net_report_cad_net_point_with_no_copper - false\n"
    " net_filter_short_broken_options - No Filter\n"
    " net_enable_calculation_report - true\n"
    " net_compare_to_consider_sm - false"
)


def _clip(text: str, limit: int = 400) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit] + "…"


def compare_params(job: str) -> Tuple[Tuple[str, object], ...]:
    """拼装 netlist_compare 参数：全部固定，仅 job1/job2 用当前料号替换录制里的料号。"""
    return tuple(
        (key, job if value is _JOB_SENTINEL else value)
        for key, value in NETLIST_COMPARE_PARAMS
    )


class NetlistCompareService(NetlistCompareServiceProtocol):
    def __init__(self, client: GenesisClient, job: Optional[str] = None,
                 step: Optional[str] = None) -> None:
        self._client = client
        self._job = job
        self._step = step

    def load_context(self) -> NetlistCompareContext:
        job = step = ""
        try:
            job, step = self._client.resolve_context(
                self._job, self._step,
                error_message="未检测到当前打开的料号 Step，请先在 Genesis 中打开工单。",
            )
            steps = self._client.list_steps(job) or (step,)
            missing = [name for name in (STEP_ORIG, STEP_EDIT) if name.strip().lower()
                       not in {item.strip().lower() for item in steps}]
            return NetlistCompareContext(job, step, tuple(steps), tuple(missing))
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("读取网络对比上下文失败")
            return NetlistCompareContext(job, step, error_message=str(exc))

    def run(self, request: NetlistCompareRequest) -> NetlistCompareResult:
        job = (request.job or "").strip()
        if not job:
            return NetlistCompareResult(False, "", message="请提供有效的工单。")

        client = self._client
        ver = (request.ver or "").strip()
        unit_errors: List[str] = []
        notes: List[str] = []
        try:
            steps = client.list_steps(job)
            lowered = {name.strip().lower() for name in steps}
            missing = [name for name in (STEP_ORIG, STEP_EDIT) if name not in lowered]
            if missing:
                return NetlistCompareResult(
                    False, job,
                    message=f"工单 {job} 缺少对比所需 Step：{'、'.join(missing)}（需要 orig 与 edit）。",
                )
            with client.metric_units(unit_errors):
                self._send_chain(job, ver, notes)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("网络对比执行失败")
            return NetlistCompareResult(
                False, job, cleanup_notes=tuple(notes + unit_errors),
                message=f"网络对比执行失败：{exc}",
            )

        notes.extend(unit_errors)
        message = "已按录制命令链打开 Genesis 网络对比窗口（orig ↔ edit）。"
        if notes:
            message += "\n" + "\n".join(notes)
        return NetlistCompareResult(True, job, tuple(notes), message)

    def _send_chain(self, job: str, ver: str, notes: List[str]) -> None:
        """按采集包顺序逐字发命令；任一命令失败即中止（checked_com）。"""
        com = self._client.checked_com

        # 1) 启动 NetList 脚本（name 直传 EXE，env1/2/3 逐字照录制，ver 由界面传入，默认空）
        com("script_run", name=NETLIST_SCRIPT,
            env1=f"JOB={job}", env2=f"STEP={STEP_EDIT}", env3=f"ver={ver}",
            params=SCRIPT_PARAMS)

        # 2) 单位切 mm（metric_units 会统一处理；录制显式发一次，照抄）
        com("units", type="mm")

        # 3) 三个 info 存在性检查（orig/edit step 与 matrix row）
        com("info", out_file="C:/genesis/share/tmp/info_csh.9208", write_mode="replace",
            args=f" -t step -e {job}/{STEP_ORIG} -d EXISTS")
        com("info", out_file="C:/genesis/share/tmp/info_csh.9208", write_mode="replace",
            args=f" -t step -e {job}/{STEP_EDIT} -d EXISTS")
        com("info", out_file="C:/genesis/share/tmp/info_csh.9208", write_mode="replace",
            units="mm", args=f" -t matrix -e {job}/matrix -d ROW")

        # 4) 打开矩阵 → 设 gko context → 关闭矩阵
        com("open_entity", name="matrix", type="matrix", iconic="no", job=job)
        com("matrix_layer_context", layer=MATRIX_CONTEXT_LAYER, context="misc",
            matrix="matrix", job=job)
        com("matrix_page_close", matrix="matrix", job=job)

        # 5) 打开网络对比窗口
        com("netlist_page_open", job1=job, job2=job, set="yes")

        # 6) recalc + ref_update（cur/ref 两套；orig→top，edit→bottom）
        com("netlist_recalc", step=STEP_ORIG, layer_list="", type="cur", display="top", job=job)
        com("netlist_ref_update", source="cur", step=STEP_ORIG, radius=0, reduce="yes", job=job)
        com("netlist_recalc", step=STEP_EDIT, layer_list="", type="cur", display="bottom", job=job)
        com("netlist_ref_update", source="cur", step=STEP_EDIT, radius=0, reduce="yes", job=job)
        com("netlist_recalc", step=STEP_ORIG, layer_list="", type="ref", display="top", job=job)
        com("netlist_recalc", step=STEP_EDIT, layer_list="", type="ref", display="bottom", job=job)

        # 7) 执行对比（display=yes：Genesis 弹窗显示结果）
        com("netlist_compare", **dict(compare_params(job)))
        notes.append("已打开 Genesis 网络对比窗口（orig ↔ edit，结果由 Genesis 显示）")
